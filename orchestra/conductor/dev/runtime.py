from __future__ import annotations

import os
import shutil
import socket
import sys
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from pathlib import Path

from orchestra.canon.project_config import (
    DevConfig,
    DevService,
    ProjectConfigError,
    load_project_config,
)
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.workspace import ORCHESTRA_STORE_ENV
from orchestra.conductor.dev.confine import (
    ConfineError,
    require_sandbox,
    service_policy,
    wrap_service,
)
from orchestra.conductor.dev.paths import (
    PathError,
    ensure_private_dir,
    environment_dir,
    environment_id,
    inspect_service_cwd,
    resolve_worktree,
    service_cwd,
    state_root,
)
from orchestra.conductor.dev.store import (
    DATA_DIR,
    LOG_DIR,
    STOP_NAME,
    TMP_DIR,
    identity_json,
    metadata_lock,
    open_private_log,
    parse_identity,
    read_log_tail,
    read_metadata,
    write_metadata,
    write_policy,
)
from orchestra.conductor.dev.types import (
    DoctorReport,
    EnvironmentStatus,
    LogChunk,
    ServiceStatus,
)
from orchestra.tools.cli_tool import (
    CliTool,
    ProcessIdentity,
    identity_matches,
    process_alive,
    process_start_time,
    reap_process,
    try_signal_owned_group,
)
from orchestra.tools.errors import OrchestraError

_LOG_CONTEXT = 40
_START_WAIT = 1800.0
_STOP_WAIT = 5.0
_PREPARE_TIMEOUT = 1800.0
_PORT_ATTEMPTS = 5
_DROP_ENV_PREFIXES = ("CANON_",)
_DROP_ENV_KEYS = frozenset(
    {
        "ORCHESTRA_JOB",
        ORCHESTRA_STORE_ENV,
        "ORCHESTRA_PINNED_CODE",
        "ORCHESTRA_PROCESS_TREE",
        "ORCHESTRA_PROCESS_OWNER",
    }
)


class DevError(OrchestraError):
    """A development runtime command failed."""


class DevRuntime:
    def __init__(
        self,
        cwd: Path,
        *,
        owner: str = "human",
        confine: bool = False,
        config: DevConfig | None = None,
    ) -> None:
        self._cwd = cwd
        self._owner = owner
        self._confine = confine
        self._config = config

    def up(self) -> EnvironmentStatus:
        worktree, config = self._load()
        if self._confine:
            try:
                require_sandbox()
            except ConfineError as error:
                raise DevError(str(error)) from error
        root = self._prepare_root(worktree)
        deadline = time.time() + _START_WAIT
        while True:
            with self._lock(root):
                metadata = self._reconcile(root, worktree, config)
                if metadata is not None and metadata.get("state") == "healthy":
                    metadata = self._touch(root) or metadata
                    return self._status_from(metadata)
                if metadata is not None and metadata.get("state") == "starting":
                    supervisor = parse_identity(metadata.get("supervisor"))
                    if supervisor is not None and identity_matches(supervisor):
                        pass
                    else:
                        metadata = None
                if metadata is None or metadata.get("state") in {"stopped", "failed", None}:
                    stop = root / STOP_NAME
                    if stop.exists():
                        stop.unlink()
                    generation = uuid.uuid4().hex
                    marker = f"{environment_id(worktree)}:{generation}"
                    owner_start = process_start_time(os.getpid())
                    if owner_start is None:
                        raise DevError("cannot record the owner process identity")
                    write_policy(root, config_json(config))
                    write_metadata(
                        root,
                        {
                            "environment_id": environment_id(worktree),
                            "worktree": str(worktree),
                            "owner": self._owner,
                            "owner_identity": {
                                "pid": os.getpid(),
                                "start_time": owner_start,
                            },
                            "seed": config.seed,
                            "state": "starting",
                            "generation": generation,
                            "marker": marker,
                            "confine": self._confine,
                            "idle_timeout": config.idle_timeout,
                            "last_activity": time.time(),
                            "preview_url": "",
                            "services": {},
                            "unresolved": [],
                            "error": "",
                        },
                    )
                    self._spawn_supervisor(worktree, root, marker)
            status = self._wait_until(root, deadline, wanted={"healthy", "failed"})
            if status.state == "healthy":
                return status
            if status.state == "failed":
                raise DevError(self._failure_message(root, status))
            if time.time() >= deadline:
                raise DevError("timed out waiting for the environment to become healthy")

    def status(self) -> EnvironmentStatus:
        worktree, config = self._load()
        root = environment_dir(worktree)
        if not root.exists():
            return self._stopped_status(worktree, config)
        with self._lock(root):
            metadata = self._reconcile(root, worktree, config)
            if metadata is None:
                return self._stopped_status(worktree, config)
            self._assert_owner(root, worktree, metadata)
            if metadata.get("state") == "healthy":
                metadata = self._touch(root) or metadata
            return self._status_from(metadata)

    def logs(self, service: str | None = None) -> tuple[LogChunk, ...]:
        worktree, config = self._load()
        names = tuple(config.services) if service is None else (service,)
        if service is not None and service not in config.services:
            raise DevError(f"unknown service: {service}")
        root = environment_dir(worktree)
        chunks: list[LogChunk] = []
        for name in names:
            path = root / LOG_DIR / f"{name}.log"
            chunks.append(LogChunk(name, read_log_tail(path, limit=200)))
        if root.exists():
            with self._lock(root):
                metadata = read_metadata(root)
                self._assert_owner(root, worktree, metadata)
                if metadata is not None and metadata.get("state") == "healthy":
                    self._touch(root)
        return tuple(chunks)

    def reset(self) -> EnvironmentStatus:
        worktree, config = self._load()
        root = self._prepare_root(worktree)
        if self._confine:
            try:
                require_sandbox()
            except ConfineError as error:
                raise DevError(str(error)) from error
        with self._lock(root):
            metadata = self._reconcile(root, worktree, config)
            self._assert_owner(root, worktree, metadata)
            prepare_error = self._run_prepare(worktree, root, config)
            if prepare_error:
                raise DevError(prepare_error)
            snapshot = metadata
            self._request_stop(root)
        self._wait_for_owned_exit(snapshot)
        unresolved = self._stop_owned(root, snapshot, request_stop=False)
        if unresolved:
            raise DevError("unresolved cleanup: " + "; ".join(unresolved))
        with self._lock(root):
            self._wipe_disposable(root)
        return self.up()

    def down(self) -> EnvironmentStatus:
        worktree, config = self._load_optional()
        if config is None:
            worktree = resolve_worktree(self._cwd)
            config_seed = "default"
        else:
            config_seed = config.seed
        root = environment_dir(worktree)
        if not root.exists():
            return EnvironmentStatus(
                environment_id(worktree),
                self._owner,
                "stopped",
                str(worktree),
                "",
                config_seed,
                (),
                (),
            )
        with self._lock(root):
            metadata = read_metadata(root)
            if metadata is None:
                return (
                    self._stopped_status(worktree, config)
                    if config
                    else EnvironmentStatus(
                        environment_id(worktree),
                        self._owner,
                        "stopped",
                        str(worktree),
                        "",
                        config_seed,
                        (),
                        (),
                    )
                )
            self._assert_owner(root, worktree, metadata)
            snapshot = metadata
            self._request_stop(root)
        self._wait_for_owned_exit(snapshot)
        unresolved = self._stop_owned(root, snapshot, request_stop=False)
        with self._lock(root):
            current = read_metadata(root) or snapshot
            updated = dict(current)
            updated["state"] = "stopped" if not unresolved else "failed"
            updated["unresolved"] = list(unresolved)
            updated["supervisor"] = None
            services = updated.get("services")
            if isinstance(services, dict):
                cleared: dict[str, JsonValue] = {}
                for name, item in services.items():
                    if isinstance(item, dict):
                        stopped = dict(item)
                        stopped["health"] = "stopped"
                        cleared[name] = stopped
                updated["services"] = cleared
            write_metadata(root, updated)
            status = self._status_from(updated)
        if status.unresolved:
            raise DevError("unresolved cleanup: " + "; ".join(status.unresolved))
        return status

    def release(self) -> EnvironmentStatus:
        worktree, _config = self._load_optional()
        root = environment_dir(worktree)
        if root.exists():
            metadata = read_metadata(root)
            recorded = None if metadata is None else metadata.get("owner")
            if isinstance(recorded, str) and recorded not in {self._owner, "human"}:
                raise DevError("refusing to release an environment owned by another job")
        status = self.down()
        if root.exists():
            with self._lock(root):
                metadata = read_metadata(root)
                self._assert_owner(root, worktree, metadata)
                self._wipe_disposable(root)
        return status

    def doctor(self) -> DoctorReport:
        checks: list[tuple[str, bool, str]] = []
        if os.name != "posix":
            checks.append(("unix", False, "the development runtime requires a Unix host"))
        else:
            checks.append(("unix", True, "posix process groups are available"))
        worktree, config = self._load()
        checks.append(("worktree", True, str(worktree)))
        checks.append(("config", True, f"{len(config.services)} service(s)"))
        root = state_root()
        ensure_private_dir(root)
        probe = root / ".doctor"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        checks.append(("state", True, str(root)))
        for service in config.services.values():
            cwd, cwd_error = inspect_service_cwd(worktree, service.cwd)
            if cwd is None:
                checks.append((f"{service.name}.cwd", False, cwd_error))
            else:
                checks.append((f"{service.name}.cwd", True, str(cwd)))
            executable = service.argv[0]
            found = Path(executable).is_file() or shutil.which(executable) is not None
            checks.append(
                (
                    f"{service.name}.argv",
                    found,
                    executable if found else f"executable not found: {executable}",
                )
            )
        return DoctorReport(all(item[1] for item in checks), tuple(checks))

    def _load(self) -> tuple[Path, DevConfig]:
        try:
            worktree = resolve_worktree(self._cwd)
        except PathError as error:
            raise DevError(str(error)) from error
        return worktree, self._require_dev(worktree)

    def _load_optional(self) -> tuple[Path, DevConfig | None]:
        try:
            worktree = resolve_worktree(self._cwd)
        except PathError as error:
            raise DevError(str(error)) from error
        if self._config is not None:
            return worktree, self._config
        try:
            loaded = load_project_config(worktree)
        except ProjectConfigError as error:
            raise DevError(str(error)) from error
        return worktree, loaded.dev

    def _require_dev(self, worktree: Path) -> DevConfig:
        if self._config is not None:
            config = self._config
        else:
            try:
                loaded = load_project_config(worktree)
            except ProjectConfigError as error:
                raise DevError(str(error)) from error
            if loaded.dev is None:
                raise DevError("missing [dev] configuration")
            config = loaded.dev
        for service in config.services.values():
            try:
                service_cwd(worktree, service.cwd)
            except PathError as error:
                raise DevError(str(error)) from error
        return config

    def _prepare_root(self, worktree: Path) -> Path:
        ensure_private_dir(state_root())
        root = environment_dir(worktree)
        ensure_private_dir(root)
        ensure_private_dir(root / LOG_DIR)
        ensure_private_dir(root / DATA_DIR)
        ensure_private_dir(root / TMP_DIR)
        return root

    def _lock(self, root: Path) -> AbstractContextManager[None]:
        return metadata_lock(root)

    def _spawn_supervisor(self, worktree: Path, root: Path, marker: str) -> None:
        log = open_private_log(root / LOG_DIR / "supervisor.log")
        try:
            handle = CliTool(worktree).start_process(
                [sys.executable, "-m", "orchestra.conductor.dev.supervisor", str(root)],
                cwd=worktree,
                env=self._child_env({}),
                stdout=log,
                stderr=log,
                owner_marker=marker,
            )
        finally:
            os.close(log)
        identity = handle.identity
        deadline = time.time() + 1.0
        while identity is None and time.time() < deadline and handle.returncode is None:
            time.sleep(0.02)
            identity = handle.identity
        if identity is None:
            handle.terminate_group()
            raise DevError("supervisor started without a verified identity")
        threading.Thread(target=handle.wait, daemon=True).start()
        metadata = read_metadata(root) or {}
        updated = dict(metadata)
        updated["supervisor"] = identity_json(identity)
        write_metadata(root, updated)

    def _wait_until(self, root: Path, deadline: float, *, wanted: set[str]) -> EnvironmentStatus:
        while time.time() < deadline:
            metadata = read_metadata(root)
            if metadata is not None and metadata.get("state") in wanted:
                return self._status_from(metadata)
            time.sleep(0.05)
        metadata = read_metadata(root)
        if metadata is None:
            raise DevError("environment metadata disappeared during startup")
        return self._status_from(metadata)

    def _reconcile(self, root: Path, worktree: Path, config: DevConfig) -> JsonObject | None:
        metadata = read_metadata(root)
        if metadata is None:
            return None
        recorded = metadata.get("worktree")
        if recorded != str(worktree):
            raise DevError("runtime metadata belongs to a different worktree")
        self._assert_owner(root, worktree, metadata)
        state = metadata.get("state")
        supervisor = parse_identity(metadata.get("supervisor"))
        supervisor_alive = supervisor is not None and identity_matches(supervisor)
        if state in {"healthy", "starting"} and not supervisor_alive:
            unresolved = self._stop_owned(root, metadata, include_supervisor=False)
            updated = dict(metadata)
            updated["state"] = "stopped" if not unresolved else "failed"
            updated["unresolved"] = list(unresolved)
            updated["supervisor"] = None
            services = updated.get("services")
            if isinstance(services, dict):
                cleared: dict[str, JsonValue] = {}
                for name, item in services.items():
                    if isinstance(item, dict):
                        stopped = dict(item)
                        stopped["health"] = (
                            "stopped" if not unresolved else item.get("health", "failed")
                        )
                        cleared[name] = stopped
                updated["services"] = cleared
            write_metadata(root, updated)
            if unresolved:
                raise DevError("unresolved cleanup: " + "; ".join(unresolved))
            return read_metadata(root)
        if state == "healthy":
            services = metadata.get("services")
            if isinstance(services, dict):
                for name, item in services.items():
                    if not isinstance(item, dict):
                        continue
                    identity = parse_identity(item.get("identity"))
                    if identity is None or not identity_matches(identity):
                        updated = dict(metadata)
                        updated["state"] = "failed"
                        updated["error"] = f"service {name} is no longer owned"
                        write_metadata(root, updated)
                        return read_metadata(root)
        _ = config
        return metadata

    def _request_stop(self, root: Path) -> None:
        stop = root / STOP_NAME
        stop.write_text("stop\n", encoding="utf-8")
        stop.chmod(0o600)

    def _stop_owned(
        self,
        root: Path,
        metadata: JsonObject | None,
        *,
        include_supervisor: bool = True,
        request_stop: bool = True,
    ) -> tuple[str, ...]:
        if metadata is None:
            return ()
        unresolved: list[str] = []
        services = metadata.get("services")
        if isinstance(services, dict):
            for name, item in services.items():
                if not isinstance(item, dict):
                    continue
                problem = self._stop_identity(
                    parse_identity(item.get("identity")), f"service {name}"
                )
                if problem:
                    unresolved.append(problem)
        if include_supervisor:
            problem = self._stop_identity(parse_identity(metadata.get("supervisor")), "supervisor")
            if problem:
                unresolved.append(problem)
        if request_stop:
            self._request_stop(root)
        return tuple(unresolved)

    def _owned_identities(self, metadata: JsonObject | None) -> tuple[ProcessIdentity, ...]:
        if metadata is None:
            return ()
        found: list[ProcessIdentity] = []
        supervisor = parse_identity(metadata.get("supervisor"))
        if supervisor is not None:
            found.append(supervisor)
        services = metadata.get("services")
        if isinstance(services, dict):
            for item in services.values():
                if not isinstance(item, dict):
                    continue
                identity = parse_identity(item.get("identity"))
                if identity is not None:
                    found.append(identity)
        return tuple(found)

    def _wait_for_owned_exit(self, metadata: JsonObject | None) -> None:
        identities = self._owned_identities(metadata)
        if not identities:
            return
        deadline = time.time() + _STOP_WAIT
        while time.time() < deadline:
            if all(self._identity_gone(identity) for identity in identities):
                return
            time.sleep(0.05)

    def _identity_gone(self, identity: ProcessIdentity) -> bool:
        if identity_matches(identity):
            return False
        if not process_alive(identity.pid):
            reap_process(identity.pid)
            return True
        return process_start_time(identity.pid) != identity.start_time

    def _stop_identity(self, identity: ProcessIdentity | None, label: str) -> str | None:
        if identity is None:
            return None
        if not identity_matches(identity):
            deadline = time.time() + 0.5
            while not identity_matches(identity):
                if self._identity_gone(identity):
                    return None
                if time.time() >= deadline:
                    return f"{label} pid {identity.pid} is not the owned process"
                time.sleep(0.05)
        problem = try_signal_owned_group(identity, 15)
        if problem:
            return f"{label}: {problem}"
        deadline = time.time() + _STOP_WAIT
        while time.time() < deadline:
            if not identity_matches(identity):
                return None
            time.sleep(0.05)
        problem = try_signal_owned_group(identity, 9)
        if problem:
            return f"{label}: {problem}"
        time.sleep(0.05)
        if identity_matches(identity):
            return f"{label} pid {identity.pid} is still running"
        return None

    def _assert_owner(self, root: Path, worktree: Path, metadata: JsonObject | None) -> None:
        expected = environment_dir(worktree)
        if root.resolve() != expected.resolve():
            raise DevError("refusing to modify a runtime directory that is not owned")
        if metadata is None:
            return
        if metadata.get("worktree") != str(worktree):
            raise DevError("runtime metadata belongs to a different worktree")
        if metadata.get("environment_id") != environment_id(worktree):
            raise DevError("runtime metadata identity does not match this worktree")
        recorded = metadata.get("owner")
        owner = recorded if isinstance(recorded, str) and recorded else "human"
        if owner != self._owner:
            raise DevError("refusing to control an environment owned by another job")

    def _wipe_disposable(self, root: Path) -> None:
        for name in (DATA_DIR, TMP_DIR):
            path = root / name
            if path.exists():
                shutil.rmtree(path)
            ensure_private_dir(path)

    def _run_prepare(self, worktree: Path, root: Path, config: DevConfig) -> str:
        seed = config.seed
        for service in config.services.values():
            if not service.prepare:
                continue
            env = self._child_env(
                {
                    "ORCHESTRA_DEV_WORKTREE": str(worktree),
                    "ORCHESTRA_DEV_SERVICE": service.name,
                    "ORCHESTRA_DEV_DATA": str(root / DATA_DIR),
                    "ORCHESTRA_DEV_TMP": str(root / TMP_DIR),
                    "ORCHESTRA_DEV_SEED": seed,
                }
            )
            argv = expand_argv(
                service.prepare,
                {
                    "data": str(root / DATA_DIR),
                    "tmp": str(root / TMP_DIR),
                    "cwd": str(service_cwd(worktree, service.cwd)),
                    "seed": seed,
                },
            )
            command = argv
            if self._confine:
                try:
                    policy = service_policy(worktree, root, config)
                    command = wrap_service(argv, policy)
                    env = {**env, **policy.env}
                except ConfineError as error:
                    raise DevError(str(error)) from error
            result = CliTool(worktree, timeout=_PREPARE_TIMEOUT, env=env).capture_group(command)
            if result.returncode != 0:
                detail = (result.stderr or result.stdout).strip()
                return f"service {service.name} preparation failed: {detail}"
        return ""

    def _touch(self, root: Path) -> JsonObject | None:
        metadata = read_metadata(root)
        if metadata is None or metadata.get("state") != "healthy":
            return metadata
        updated = dict(metadata)
        updated["last_activity"] = time.time()
        write_metadata(root, updated)
        return updated

    def _status_from(self, metadata: Mapping[str, JsonValue]) -> EnvironmentStatus:
        services_value = metadata.get("services")
        services: list[ServiceStatus] = []
        if isinstance(services_value, dict):
            for name, item in services_value.items():
                if not isinstance(item, dict):
                    continue
                port = item.get("port")
                services.append(
                    ServiceStatus(
                        name,
                        str(item.get("health", "unknown")),
                        str(item.get("url", "")),
                        port if type(port) is int else None,
                        str(item.get("log", "")),
                    )
                )
        unresolved_value = metadata.get("unresolved")
        unresolved = (
            tuple(str(item) for item in unresolved_value)
            if isinstance(unresolved_value, list)
            else ()
        )
        return EnvironmentStatus(
            str(metadata.get("environment_id", "")),
            str(metadata.get("owner", "")),
            str(metadata.get("state", "stopped")),
            str(metadata.get("worktree", "")),
            str(metadata.get("preview_url", "")),
            str(metadata.get("seed", "")),
            tuple(services),
            unresolved,
        )

    def _stopped_status(self, worktree: Path, config: DevConfig | None) -> EnvironmentStatus:
        seed = config.seed if config is not None else "default"
        return EnvironmentStatus(
            environment_id(worktree),
            self._owner,
            "stopped",
            str(worktree),
            "",
            seed,
            (),
            (),
        )

    def _failure_message(self, root: Path, status: EnvironmentStatus) -> str:
        metadata = read_metadata(root) or {}
        error = str(metadata.get("error", "startup failed"))
        logs: list[str] = []
        for service in status.services:
            if service.health == "failed":
                tail = read_log_tail(root / LOG_DIR / f"{service.name}.log", limit=_LOG_CONTEXT)
                logs.append(f"{service.name}: {tail}" if tail else service.name)
        context = "\n".join(logs)
        return f"{error}\n{context}".strip()

    def _child_env(self, extra: Mapping[str, str]) -> dict[str, str]:
        env = {
            key: value
            for key, value in os.environ.items()
            if key not in _DROP_ENV_KEYS and not key.startswith(_DROP_ENV_PREFIXES)
        }
        env.update(extra)
        return env


def allocate_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
    if not isinstance(port, int):
        raise DevError("cannot allocate a loopback port")
    return port


def config_json(config: DevConfig) -> dict[str, JsonValue]:
    services: dict[str, JsonValue] = {}
    for name, service in config.services.items():
        services[name] = {
            "name": service.name,
            "argv": list(service.argv),
            "cwd": service.cwd,
            "depends_on": list(service.depends_on),
            "prepare": list(service.prepare),
            "readiness": {
                "kind": service.readiness.kind,
                "timeout": service.readiness.timeout,
                "path": service.readiness.path,
                "argv": list(service.readiness.argv),
            },
        }
    return {
        "idle_timeout": config.idle_timeout,
        "seed": config.seed,
        "preview": config.preview,
        "services": services,
    }


def expand_argv(argv: Sequence[str], values: Mapping[str, str]) -> list[str]:
    expanded: list[str] = []
    for item in argv:
        text = item
        for key, value in values.items():
            text = text.replace("{" + key + "}", value)
        expanded.append(text)
    return expanded


def service_environment(
    *,
    worktree: Path,
    root: Path,
    service: DevService,
    port: int,
    seed: str,
    urls: Mapping[str, str],
) -> dict[str, str]:
    host = "127.0.0.1"
    url = f"http://{host}:{port}/"
    env = {
        "ORCHESTRA_DEV_WORKTREE": str(worktree),
        "ORCHESTRA_DEV_SERVICE": service.name,
        "ORCHESTRA_DEV_HOST": host,
        "ORCHESTRA_DEV_PORT": str(port),
        "ORCHESTRA_DEV_URL": url,
        "ORCHESTRA_DEV_DATA": str(root / DATA_DIR),
        "ORCHESTRA_DEV_TMP": str(root / TMP_DIR),
        "ORCHESTRA_DEV_SEED": seed,
    }
    for name, allocated in urls.items():
        env[f"ORCHESTRA_DEV_SERVICE_{name.upper().replace('-', '_')}_URL"] = allocated
    return env

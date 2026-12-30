from __future__ import annotations

import os
import socket
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.workspace import ORCHESTRA_STORE_ENV
from orchestra.conductor.dev.confine import (
    ConfineError,
    check_service_roots,
    require_sandbox,
    service_policy,
    wrap_service,
)
from orchestra.conductor.dev.paths import (
    AssignedWorktree,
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
    idle_operations,
    metadata_lock,
    metadata_path,
    open_private_log,
    operation_lease,
    parse_identity,
    policy_path,
    read_log_tail,
    read_metadata,
    remove_tree,
    write_metadata,
    write_policy,
)
from orchestra.conductor.dev.types import (
    DoctorReport,
    EnvironmentStatus,
    LogChunk,
    ServiceStatus,
)
from orchestra.config.project_config import (
    DevConfig,
    DevService,
    ProjectConfigError,
    load_project_config,
)
from orchestra.tools import pinned_code
from orchestra.tools.cli_tool import (
    CliTool,
    ProcessIdentity,
    identity_matches,
    owned_processes,
    process_alive,
    process_ownership_supported,
    process_start_time,
    reap_process,
    try_signal_owned_group,
    try_signal_owned_process,
)
from orchestra.tools.errors import OrchestraError, ToolError
from orchestra.tools.sandbox import SandboxPolicy

IDENTITY_WAIT = 5.0
RESET_MARKER = "@reset"
_OWNERSHIP_UNSUPPORTED = "process ownership requires a Linux host with a readable /proc"
_LOG_CONTEXT = 40
_START_WAIT = 1800.0
_STOP_WAIT = 5.0
_PREPARE_TIMEOUT = 1800.0
_PORT_ATTEMPTS = 5
_DROP_ENV_PREFIXES = ("CANON_", "ORCHESTRA_DEV_")
_DROP_ENV_KEYS = frozenset(
    {
        "ORCHESTRA_JOB",
        ORCHESTRA_STORE_ENV,
        "ORCHESTRA_PINNED_CODE",
        "ORCHESTRA_PROCESS_TREE",
        "ORCHESTRA_PROCESS_OWNER",
        "UV_PROJECT_ENVIRONMENT",
        "VIRTUAL_ENV",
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
        assigned: AssignedWorktree | None = None,
        outputs: Sequence[str] | None = None,
    ) -> None:
        self._assigned = assigned
        self._outputs = None if outputs is None else tuple(outputs)
        self._cwd = cwd
        self._owner = owner
        self._confine = confine
        self._config = config

    def up(self) -> EnvironmentStatus:
        worktree, config = self._load()
        if not process_ownership_supported():
            raise DevError(_OWNERSHIP_UNSUPPORTED)
        self._require_confinement(worktree, config)
        root = self._prepare_root(worktree)
        with self._lease(root):
            return self._up(worktree, root, config)

    def _lease(self, root: Path) -> AbstractContextManager[None]:
        return operation_lease(root) if self._owner == "human" else nullcontext()

    def _up(self, worktree: Path, root: Path, config: DevConfig) -> EnvironmentStatus:
        deadline = time.time() + _START_WAIT
        self._await_exiting_human(root)
        while True:
            leftover: JsonObject | None = None
            with self._lock(root):
                metadata = self._reconcile(root, worktree, config, claim=True)
                if metadata is not None and metadata.get("state") == "healthy":
                    metadata = self._touch(root) or metadata
                    return self._status_from(metadata)
                if metadata is not None and metadata.get("state") == "starting":
                    generation = str(metadata.get("generation", ""))
                elif metadata is not None and self._has_leftovers(metadata):
                    leftover = metadata
                    self._request_stop(root)
                    generation = ""
                else:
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
                            "outputs": None if self._outputs is None else list(self._outputs),
                            "idle_timeout": config.idle_timeout,
                            "last_activity": time.time(),
                            "preview_url": "",
                            "services": {},
                            "unresolved": [],
                            "error": "",
                        },
                    )
                    try:
                        self._spawn_supervisor(root, marker)
                    except BaseException:
                        failed = read_metadata(root)
                        if failed is not None and failed.get("state") == "starting":
                            write_metadata(
                                root,
                                {
                                    **failed,
                                    "state": "failed",
                                    "error": "supervisor could not be started",
                                },
                            )
                        raise
            if leftover is not None:
                self._retire(root, leftover, state="stopped", error="")
                continue
            status = self._wait_until(root, deadline, generation)
            if status.state == "healthy":
                return status
            if status.state == "failed":
                raise DevError(self._failure_message(root, status))
            return self._expire_start(root, config, generation)

    def _expire_start(self, root: Path, config: DevConfig, generation: str) -> EnvironmentStatus:
        with self._lock(root):
            metadata = self._starting_metadata(root, generation)
            status = self._status_from(metadata)
            if status.state == "healthy":
                return status
            if status.state == "failed":
                raise DevError(self._failure_message(root, status))
            message = self._timeout_message(root, config, status)
            self._request_stop(root)
        self._retire(root, metadata, state="failed", error=message)
        raise DevError(message)

    def _retire(
        self, root: Path, snapshot: JsonObject, *, state: str, error: str
    ) -> EnvironmentStatus:
        unresolved = self._halt(root, snapshot)
        with self._lock(root):
            current = read_metadata(root)
            same = current is not None and current.get("generation") == snapshot.get("generation")
            updated = self._retired(
                current if same and current is not None else snapshot,
                snapshot,
                unresolved,
                state=state,
            )
            if error:
                updated["error"] = error
            if same:
                write_metadata(root, updated)
        if unresolved:
            detail = "unresolved cleanup: " + "; ".join(unresolved)
            raise DevError(f"{error}\n{detail}" if error else detail)
        return self._status_from(updated)

    def _halt(self, root: Path, snapshot: JsonObject) -> tuple[str, ...]:
        self._wait_for_owned_exit(snapshot)
        current = read_metadata(root)
        if current is not None and current.get("generation") == snapshot.get("generation"):
            merged = dict(current)
            if parse_identity(merged.get("supervisor")) is None:
                merged["supervisor"] = snapshot.get("supervisor")
            merged["services"] = _merged_services(snapshot, current)
            return self._stop_owned(root, merged, request_stop=False)
        return self._stop_owned(root, snapshot, request_stop=False)

    def _retired(
        self,
        current: JsonObject,
        snapshot: JsonObject,
        unresolved: Sequence[str],
        *,
        state: str,
    ) -> JsonObject:
        updated = dict(current)
        updated["state"] = state if not unresolved else "failed"
        updated["unresolved"] = list(unresolved)
        if unresolved:
            if parse_identity(updated.get("supervisor")) is None:
                updated["supervisor"] = snapshot.get("supervisor")
            updated["services"] = _merged_services(snapshot, current)
        else:
            updated["supervisor"] = None
            updated = _without_reset(updated)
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
        return updated

    def _has_leftovers(self, metadata: JsonObject) -> bool:
        if metadata.get("unresolved"):
            return True
        if any(not self._identity_gone(identity) for identity in self._owned_identities(metadata)):
            return True
        marker = _environment_marker(metadata)
        return marker is None or bool(owned_processes(marker))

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

    def inspect(self) -> EnvironmentStatus:
        """Return observed status without claiming ownership or renewing idle time."""
        worktree, config = self._load()
        root = environment_dir(worktree)
        if not root.exists():
            return self._stopped_status(worktree, config)
        metadata = read_metadata(root)
        if metadata is None:
            return self._stopped_status(worktree, config)
        self._assert_identity(root, worktree, metadata)
        return self._status_from(self._observed(metadata))

    def inspect_logs(self, service: str | None = None) -> tuple[LogChunk, ...]:
        """Return bounded log tails without claiming ownership or renewing idle time."""
        worktree, config = self._load()
        names = tuple(config.services) if service is None else (service,)
        if service is not None and service not in config.services:
            raise DevError(f"unknown service: {service}")
        root = environment_dir(worktree)
        if not root.exists():
            return tuple(LogChunk(name, "") for name in names)
        metadata = read_metadata(root)
        self._assert_identity(root, worktree, metadata)
        return tuple(
            LogChunk(name, read_log_tail(root / LOG_DIR / f"{name}.log", limit=200))
            for name in names
        )

    def logs(self, service: str | None = None) -> tuple[LogChunk, ...]:
        worktree, config = self._load()
        names = tuple(config.services) if service is None else (service,)
        if service is not None and service not in config.services:
            raise DevError(f"unknown service: {service}")
        root = environment_dir(worktree)
        if not root.exists():
            return tuple(LogChunk(name, "") for name in names)
        with self._lock(root):
            metadata = read_metadata(root)
            self._assert_identity(root, worktree, metadata)
            if metadata is not None and self._dormant_human(root, metadata):
                return tuple(LogChunk(name, "") for name in names)
            self._assert_owner(root, worktree, metadata)
            if metadata is not None and metadata.get("state") == "healthy":
                self._touch(root)
            return tuple(
                LogChunk(name, read_log_tail(root / LOG_DIR / f"{name}.log", limit=200))
                for name in names
            )

    def reset(self) -> EnvironmentStatus:
        worktree, config = self._load()
        if not process_ownership_supported():
            raise DevError(_OWNERSHIP_UNSUPPORTED)
        self._require_confinement(worktree, config)
        root = self._prepare_root(worktree)
        with self._lease(root):
            self._reset(worktree, root, config)
            return self._up(worktree, root, config)

    def _reset(self, worktree: Path, root: Path, config: DevConfig) -> None:
        token = uuid.uuid4().hex
        with self._lock(root):
            metadata = self._reconcile(root, worktree, config, claim=True)
            self._assert_owner(root, worktree, metadata)
            if metadata is None:
                metadata = self._idle_metadata(worktree, config)
            if metadata.get("state") == "starting":
                raise DevError("cannot reset an environment that is starting")
            if _reset_active(metadata):
                raise DevError("another reset is in progress")
            generation = str(metadata.get("generation", ""))
            marker = _environment_marker(metadata)
            if marker is None:
                raise DevError("unresolved cleanup: environment owner marker is missing or invalid")
            if not any(identity.marker == marker for identity in owned_processes(marker)):
                (root / STOP_NAME).unlink(missing_ok=True)
            write_metadata(root, {**metadata, "reset": token, "reset_owner": _caller_identity()})
        try:
            prepare_error = self._run_prepare(worktree, root, config, marker, generation, token)
            with self._lock(root):
                snapshot = self._reset_metadata(root, generation, token)
                if prepare_error:
                    raise DevError(prepare_error)
                self._request_stop(root)
        finally:
            self._end_reset(root, generation, token)
        self._retire(root, snapshot, state="stopped", error="")
        with self._lock(root):
            current = read_metadata(root)
            if current is None or current.get("generation") != generation:
                raise DevError("the environment changed during reset")
            self._wipe_disposable(root)

    def _end_reset(self, root: Path, generation: str, token: str) -> None:
        with self._lock(root):
            current = read_metadata(root)
            if (
                current is None
                or current.get("generation") != generation
                or current.get("reset") != token
            ):
                return
            write_metadata(root, _without_reset(current))

    def _idle_metadata(self, worktree: Path, config: DevConfig) -> JsonObject:
        owner_start = process_start_time(os.getpid())
        if owner_start is None:
            raise DevError("cannot record the owner process identity")
        generation = uuid.uuid4().hex
        return {
            "environment_id": environment_id(worktree),
            "worktree": str(worktree),
            "owner": self._owner,
            "owner_identity": {"pid": os.getpid(), "start_time": owner_start},
            "seed": config.seed,
            "state": "stopped",
            "generation": generation,
            "marker": f"{environment_id(worktree)}:{generation}",
            "confine": self._confine,
            "idle_timeout": config.idle_timeout,
            "last_activity": time.time(),
            "preview_url": "",
            "services": {},
            "unresolved": [],
            "error": "",
        }

    def _reset_metadata(self, root: Path, generation: str, token: str) -> JsonObject:
        current = read_metadata(root)
        if (
            current is None
            or current.get("generation") != generation
            or current.get("reset") != token
            or (root / STOP_NAME).exists()
        ):
            raise DevError("reset was cancelled")
        return current

    def restart(self) -> EnvironmentStatus:
        """Stop services and start them again without wiping disposable data."""
        self.down()
        return self.up()

    def down(self) -> EnvironmentStatus:
        worktree = self._recorded_worktree()
        root = environment_dir(worktree)
        if not root.exists():
            return self._unrecorded_status(worktree)
        with self._lease(root):
            with self._lock(root):
                metadata = read_metadata(root)
                if metadata is None:
                    return self._unrecorded_status(worktree)
                self._assert_identity(root, worktree, metadata)
                if self._dormant_human(root, metadata):
                    return self._stopped_status(worktree, self._config)
                self._assert_owner(root, worktree, metadata)
                snapshot = metadata
                self._request_stop(root)
            return self._retire(root, snapshot, state="stopped", error="")

    def _unrecorded_status(self, worktree: Path) -> EnvironmentStatus:
        if self._config is not None:
            return self._stopped_status(worktree, self._config)
        try:
            config = load_project_config(worktree).dev
        except (ProjectConfigError, OSError):
            config = None
        return self._stopped_status(worktree, config)

    def release(self) -> EnvironmentStatus:
        worktree = self._recorded_worktree()
        root = environment_dir(worktree)
        if not root.exists():
            return self._stopped_status(worktree, self._config)
        with self._lease(root):
            return self._release(worktree, root)

    def _release(self, worktree: Path, root: Path) -> EnvironmentStatus:
        with self._lock(root):
            snapshot = read_metadata(root)
            recorded = None if snapshot is None else snapshot.get("owner")
            if isinstance(recorded, str) and recorded not in {self._owner, "human"}:
                raise DevError("refusing to release an environment owned by another job")
            if snapshot is not None and recorded == "human" and self._owner != "human":
                self._assert_identity(root, worktree, snapshot)
                return self._status_from(snapshot)
            self._assert_owner(root, worktree, snapshot)
            if snapshot is None:
                self._discard(root)
                return self._stopped_status(worktree, self._config)
            self._request_stop(root)
        status = self._retire(root, snapshot, state="stopped", error="")
        with self._lock(root):
            current = read_metadata(root)
            if current is not None and current.get("generation") == snapshot.get("generation"):
                self._assert_owner(root, worktree, current)
                self._discard(root)
        return status

    def _discard(self, root: Path) -> None:
        self._wipe_disposable(root)
        for path in (metadata_path(root), policy_path(root), root / STOP_NAME):
            path.unlink(missing_ok=True)
        logs = root / LOG_DIR
        remove_tree(logs)
        ensure_private_dir(logs)

    def doctor(self) -> DoctorReport:
        checks: list[tuple[str, bool, str]] = []
        if process_ownership_supported():
            checks.append(("process-ownership", True, "process ownership is readable from /proc"))
        else:
            checks.append(("process-ownership", False, _OWNERSHIP_UNSUPPORTED))
        worktree, config = self._load()
        checks.append(("worktree", True, str(worktree)))
        checks.append(("config", True, f"{len(config.services)} service(s)"))
        root = state_root()
        ensure_private_dir(root)
        probe = root / ".doctor"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        checks.append(("state", True, str(root)))
        environment = environment_dir(worktree)
        prepared = any(service.prepare for service in config.services.values())
        for service in config.services.values():
            cwd, cwd_error = inspect_service_cwd(worktree, service.cwd)
            if cwd is None:
                checks.append((f"{service.name}.cwd", False, cwd_error))
                continue
            checks.append((f"{service.name}.cwd", True, str(cwd)))
            values = service_values(environment, cwd, 0, config.seed)
            commands = [("argv", service.argv, cwd)]
            if service.prepare:
                commands.append(("prepare", service.prepare, worktree))
            if service.readiness.argv:
                commands.append(("readiness", service.readiness.argv, cwd))
            for label, argv, launch_dir in commands:
                executable = expand_argv(argv[:1], values)[0]
                found = _find_executable(executable, launch_dir)
                if (
                    found is None
                    and prepared
                    and label != "prepare"
                    and _may_be_prepared(executable, launch_dir, worktree, environment)
                ):
                    checks.append(
                        (
                            f"{service.name}.{label}",
                            True,
                            f"unverified: {executable} is absent and preparation may provide it",
                        )
                    )
                    continue
                checks.append(
                    (
                        f"{service.name}.{label}",
                        found is not None,
                        str(found)
                        if found is not None
                        else f"executable not found: {executable} in {launch_dir}",
                    )
                )
        return DoctorReport(all(item[1] for item in checks), tuple(checks))

    def _load(self) -> tuple[Path, DevConfig]:
        try:
            if self._assigned is None:
                worktree = resolve_worktree(self._cwd)
            else:
                worktree = self._assigned.verify()
        except PathError as error:
            raise DevError(str(error)) from error
        return worktree, self._require_dev(worktree)

    def _recorded_worktree(self) -> Path:
        if self._assigned is not None:
            return self._assigned.path
        start = self._cwd.resolve()
        recorded: Path | None = None
        candidates = (start, *start.parents) if start.is_dir() else (start,)
        for candidate in candidates:
            if metadata_path(environment_dir(candidate)).is_file():
                recorded = candidate
                break
        if recorded is not None:
            nested = [
                candidate
                for candidate in (start, *start.parents)
                if candidate != recorded
                and candidate.is_relative_to(recorded)
                and (candidate / ".git").exists()
            ]
            if not nested:
                return recorded
        try:
            return resolve_worktree(self._cwd)
        except PathError as error:
            raise DevError(str(error)) from error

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

    def _require_confinement(self, worktree: Path, config: DevConfig) -> None:
        if not self._confine:
            return
        try:
            require_sandbox()
            check_service_roots(worktree, config)
        except ConfineError as error:
            raise DevError(str(error)) from error
        if pinned_code.current_code().is_relative_to(worktree):
            raise DevError("refusing to run the supervisor from code inside a confined worktree")

    def _spawn_supervisor(self, root: Path, marker: str) -> None:
        code = pinned_code.current_code()
        log = open_private_log(root / LOG_DIR / "supervisor.log")
        try:
            handle = CliTool(root).start_process(
                pinned_code.isolated_module_argv(
                    code, "orchestra.conductor.dev.supervisor", [str(root)]
                ),
                cwd=root,
                env=pinned_code.with_pin(code, self._child_env({})),
                stdout=log,
                stderr=log,
                owner_marker=marker,
            )
        finally:
            os.close(log)
        identity = handle.verified_identity(IDENTITY_WAIT)
        metadata = read_metadata(root) or {}
        updated = dict(metadata)
        if identity is None:
            exited = handle.returncode
            handle.kill_group()
            handle.wait()
            if exited is None:
                reason = "supervisor started without a verified identity"
            else:
                reason = f"supervisor exited with {exited} during startup"
            updated["state"] = "failed"
            updated["error"] = reason
            write_metadata(root, updated)
            tail = read_log_tail(root / LOG_DIR / "supervisor.log", limit=_LOG_CONTEXT)
            raise DevError(f"{reason}\n{tail}".strip())
        threading.Thread(target=handle.wait, daemon=True).start()
        updated["supervisor"] = identity_json(identity)
        write_metadata(root, updated)

    def _starting_metadata(self, root: Path, generation: str) -> JsonObject:
        metadata = read_metadata(root)
        if (
            metadata is None
            or metadata.get("generation") != generation
            or metadata.get("state") == "stopped"
            or (metadata.get("state") == "starting" and (root / STOP_NAME).exists())
        ):
            raise DevError("the environment was stopped during startup")
        return metadata

    def _wait_until(self, root: Path, deadline: float, generation: str) -> EnvironmentStatus:
        while True:
            metadata = self._starting_metadata(root, generation)
            if metadata.get("state") in {"healthy", "failed"} or time.time() >= deadline:
                return self._status_from(metadata)
            supervisor = parse_identity(metadata.get("supervisor"))
            if supervisor is not None and self._identity_gone(supervisor):
                abandoned = self._abandon_start(root, generation)
                if abandoned is not None:
                    return abandoned
            time.sleep(0.05)

    def _abandon_start(self, root: Path, generation: str) -> EnvironmentStatus | None:
        with self._lock(root):
            current = self._starting_metadata(root, generation)
            if current.get("state") != "starting":
                return None
            self._request_stop(root)
        tail = read_log_tail(root / LOG_DIR / "supervisor.log", limit=_LOG_CONTEXT)
        error = f"supervisor exited during startup\n{tail}".strip()
        self._retire(root, current, state="failed", error=error)
        retired = read_metadata(root) or current
        return self._status_from(retired)

    def _reconcile(
        self, root: Path, worktree: Path, config: DevConfig, *, claim: bool = False
    ) -> JsonObject | None:
        metadata = read_metadata(root)
        if metadata is None:
            return None
        recorded = metadata.get("worktree")
        if recorded != str(worktree):
            raise DevError("runtime metadata belongs to a different worktree")
        self._assert_identity(root, worktree, metadata)
        if self._owner != "human" and metadata.get("owner") == "human":
            with idle_operations(root) as idle:
                if idle and self._abandoned_human(metadata):
                    if claim:
                        unresolved = self._stop_owned(root, metadata, request_stop=False)
                        if unresolved:
                            raise DevError("unresolved cleanup: " + "; ".join(unresolved))
                        self._discard(root)
                    return None
        self._assert_owner(root, worktree, metadata)
        if metadata.get("reset") and not _reset_active(metadata):
            marker = _environment_marker(metadata)
            if marker is not None:
                unresolved = self._sweep_marked(f"{marker}:{RESET_MARKER}")
                if unresolved:
                    raise DevError("unresolved cleanup: " + "; ".join(unresolved))
            metadata = _without_reset(metadata)
            write_metadata(root, metadata)
        state = metadata.get("state")
        supervisor = parse_identity(metadata.get("supervisor"))
        supervisor_alive = supervisor is not None and identity_matches(supervisor)
        if state in {"healthy", "starting"} and not supervisor_alive:
            unresolved = self._stop_owned(root, metadata)
            updated = self._retired(metadata, metadata, unresolved, state="stopped")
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
        request_stop: bool = True,
    ) -> tuple[str, ...]:
        if metadata is None:
            return ()
        if request_stop:
            self._request_stop(root)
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
        problem = self._stop_identity(parse_identity(metadata.get("supervisor")), "supervisor")
        if problem:
            unresolved.append(problem)
        marker = _environment_marker(metadata)
        if marker is None:
            unresolved.append("environment owner marker is missing or invalid")
        else:
            unresolved.extend(self._sweep_marked(marker))
        return tuple(unresolved)

    def _sweep_marked(self, marker: str) -> tuple[str, ...]:
        remaining = owned_processes(marker)
        for signum in (15, 9):
            if not remaining:
                return ()
            ordered = sorted(remaining, key=lambda identity: identity.marker != marker)
            for identity in ordered:
                problem = try_signal_owned_process(identity, signum)
                if problem:
                    time.sleep(0.1)
                    problem = try_signal_owned_process(identity, signum)
                if problem:
                    return (f"owned process {identity.pid}: {problem}",)
            deadline = time.time() + _STOP_WAIT
            while True:
                remaining = owned_processes(marker)
                if not remaining or time.time() >= deadline:
                    break
                time.sleep(0.05)
        return tuple(f"owned process pid {identity.pid} is still running" for identity in remaining)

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
        if metadata is None:
            return
        marker = _environment_marker(metadata)
        if marker is None:
            return
        deadline = time.time() + _STOP_WAIT
        while time.time() < deadline:
            if not any(identity.marker == marker for identity in owned_processes(marker)):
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

    def _assert_identity(self, root: Path, worktree: Path, metadata: JsonObject | None) -> None:
        expected = environment_dir(worktree)
        if root.resolve() != expected.resolve():
            raise DevError("refusing to modify a runtime directory that is not owned")
        if metadata is None:
            return
        if metadata.get("worktree") != str(worktree):
            raise DevError("runtime metadata belongs to a different worktree")
        if metadata.get("environment_id") != environment_id(worktree):
            raise DevError("runtime metadata identity does not match this worktree")

    def _await_exiting_human(self, root: Path) -> None:
        if self._owner == "human":
            return
        metadata = read_metadata(root)
        if metadata is None or metadata.get("owner") != "human":
            return
        if metadata.get("state") == "stopped":
            self._wait_for_owned_exit(metadata)

    def _abandoned_human(self, metadata: JsonObject) -> bool:
        if metadata.get("owner") != "human" or metadata.get("unresolved"):
            return False
        if _reset_active(metadata):
            return False
        marker = _environment_marker(metadata)
        if marker is None:
            return False
        supervisor = parse_identity(metadata.get("supervisor"))
        if supervisor is not None and not self._identity_gone(supervisor):
            return False
        for identity in self._owned_identities(metadata):
            if self._identity_gone(identity):
                continue
            if not identity_matches(identity) or not identity.marker.startswith(f"{marker}:"):
                return False
        return not any(identity.marker == marker for identity in owned_processes(marker))

    def _dormant_human(self, root: Path, metadata: JsonObject) -> bool:
        if self._owner == "human" or metadata.get("owner") != "human":
            return False
        with idle_operations(root) as idle:
            return idle and self._abandoned_human(metadata)

    def _assert_owner(self, root: Path, worktree: Path, metadata: JsonObject | None) -> None:
        self._assert_identity(root, worktree, metadata)
        if metadata is None:
            return
        recorded = metadata.get("owner")
        owner = recorded if isinstance(recorded, str) and recorded else "human"
        if owner != self._owner:
            raise DevError("refusing to control an environment owned by another job")

    def _wipe_disposable(self, root: Path) -> None:
        for name in (DATA_DIR, TMP_DIR):
            path = root / name
            remove_tree(path)
            ensure_private_dir(path)

    def _run_prepare(
        self,
        worktree: Path,
        root: Path,
        config: DevConfig,
        marker: str,
        generation: str,
        token: str,
    ) -> str:
        seed = config.seed
        policy: SandboxPolicy | None = None
        if self._confine and any(service.prepare for service in config.services.values()):
            try:
                policy = service_policy(worktree, root, config, self._outputs)
            except ConfineError as error:
                raise DevError(str(error)) from error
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
            if policy is not None:
                command = wrap_service(argv, policy)
                env = {**env, **policy.env}
            self._reset_metadata(root, generation, token)
            log_path = root / LOG_DIR / f"{service.name}.log"
            log_fd = open_private_log(log_path)
            try:
                handle = CliTool(worktree).start_process(
                    command,
                    cwd=worktree,
                    env=env,
                    stdout=log_fd,
                    stderr=log_fd,
                    owner_marker=f"{marker}:{RESET_MARKER}:{service.name}",
                )
            except ToolError as error:
                raise DevError(f"service {service.name} preparation failed: {error}") from error
            finally:
                os.close(log_fd)
            deadline = time.time() + _PREPARE_TIMEOUT
            try:
                while handle.returncode is None:
                    self._reset_metadata(root, generation, token)
                    if time.time() >= deadline:
                        tail = read_log_tail(log_path, limit=_LOG_CONTEXT)
                        return f"service {service.name} preparation timed out: {tail}"
                    time.sleep(0.05)
            finally:
                if handle.returncode is None:
                    handle.kill_group()
                    handle.wait()
            self._reset_metadata(root, generation, token)
            if handle.returncode != 0:
                tail = read_log_tail(log_path, limit=_LOG_CONTEXT)
                return f"service {service.name} preparation failed: {tail}"
        return ""

    def _touch(self, root: Path) -> JsonObject | None:
        metadata = read_metadata(root)
        if metadata is None or metadata.get("state") != "healthy":
            return metadata
        updated = dict(metadata)
        updated["last_activity"] = time.time()
        write_metadata(root, updated)
        return updated

    def _observed(self, metadata: JsonObject) -> JsonObject:
        state = metadata.get("state")
        supervisor = parse_identity(metadata.get("supervisor"))
        supervisor_alive = supervisor is not None and identity_matches(supervisor)
        if state in {"healthy", "starting"} and not supervisor_alive:
            observed = dict(metadata)
            observed["state"] = "stopped" if state == "starting" else "failed"
            if state == "healthy":
                observed["error"] = "supervisor is no longer running"
            return observed
        if state == "healthy":
            services = metadata.get("services")
            if isinstance(services, dict):
                for name, item in services.items():
                    if not isinstance(item, dict):
                        continue
                    identity = parse_identity(item.get("identity"))
                    if identity is None or not identity_matches(identity):
                        observed = dict(metadata)
                        observed["state"] = "failed"
                        observed["error"] = f"service {name} is no longer owned"
                        return observed
        return metadata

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
            str(metadata.get("error", "")),
        )

    def _stopped_status(self, worktree: Path, config: DevConfig | None) -> EnvironmentStatus:
        seed = config.seed if config is not None else "default"
        return EnvironmentStatus(
            environment_id(worktree),
            "",
            "stopped",
            str(worktree),
            "",
            seed,
            (),
            (),
            "",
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

    def _timeout_message(self, root: Path, config: DevConfig, status: EnvironmentStatus) -> str:
        health = {service.name: service.health for service in status.services}
        pending = [name for name in config.services if health.get(name) != "healthy"]
        names = pending or list(config.services)
        lines = ["timed out waiting for the environment to become healthy"]
        for name in names:
            state = health.get(name, "not started")
            tail = read_log_tail(root / LOG_DIR / f"{name}.log", limit=_LOG_CONTEXT)
            lines.append(
                f"service {name} ({state}): {tail}" if tail else f"service {name} ({state})"
            )
        supervisor = read_log_tail(root / LOG_DIR / "supervisor.log", limit=_LOG_CONTEXT)
        if supervisor:
            lines.append(f"supervisor: {supervisor}")
        return "\n".join(lines)

    def _child_env(self, extra: Mapping[str, str]) -> dict[str, str]:
        env = {
            key: value
            for key, value in os.environ.items()
            if key not in _DROP_ENV_KEYS and not key.startswith(_DROP_ENV_PREFIXES)
        }
        env.update(extra)
        return env


def _caller_identity() -> dict[str, JsonValue]:
    start = process_start_time(os.getpid())
    if start is None:
        raise DevError("cannot record the owner process identity")
    return {"pid": os.getpid(), "start_time": start}


def _reset_active(metadata: Mapping[str, JsonValue]) -> bool:
    if not metadata.get("reset"):
        return False
    owner = metadata.get("reset_owner")
    if not isinstance(owner, dict):
        return False
    pid = owner.get("pid")
    start = owner.get("start_time")
    if type(pid) is not int or type(start) is not int:
        return False
    return process_alive(pid) and process_start_time(pid) == start


def _without_reset(metadata: Mapping[str, JsonValue]) -> JsonObject:
    return {key: value for key, value in metadata.items() if key not in {"reset", "reset_owner"}}


def _environment_marker(metadata: Mapping[str, JsonValue]) -> str | None:
    environment = metadata.get("environment_id")
    generation = metadata.get("generation")
    if not isinstance(environment, str) or not environment:
        return None
    if not isinstance(generation, str) or not generation:
        return None
    expected = f"{environment}:{generation}"
    return expected if metadata.get("marker") == expected else None


def _merged_services(
    snapshot: Mapping[str, JsonValue], current: Mapping[str, JsonValue]
) -> dict[str, JsonValue]:
    merged: dict[str, JsonValue] = {}
    for source in (snapshot, current):
        services = source.get("services")
        if not isinstance(services, dict):
            continue
        for name, item in services.items():
            previous = merged.get(name)
            if (
                isinstance(item, dict)
                and isinstance(previous, dict)
                and parse_identity(item.get("identity")) is None
                and parse_identity(previous.get("identity")) is not None
            ):
                merged[name] = {**item, "identity": previous["identity"]}
            else:
                merged[name] = item
    return merged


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


def _find_executable(executable: str, cwd: Path) -> Path | None:
    if os.sep in executable:
        candidates = [cwd / executable]
    else:
        search = os.environ.get("PATH", os.defpath).split(os.pathsep)
        candidates = [cwd / entry / executable for entry in search]
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def _may_be_prepared(executable: str, cwd: Path, worktree: Path, environment: Path) -> bool:
    if os.sep not in executable:
        return False
    candidate = Path(os.path.normpath(cwd / executable))
    if os.path.lexists(candidate):
        return False
    return candidate.is_relative_to(worktree) or candidate.is_relative_to(environment)


def service_values(root: Path, cwd: Path, port: int, seed: str) -> dict[str, str]:
    return {
        "host": "127.0.0.1",
        "port": str(port),
        "url": f"http://127.0.0.1:{port}/",
        "data": str(root / DATA_DIR),
        "tmp": str(root / TMP_DIR),
        "cwd": str(cwd),
        "seed": seed,
    }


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

from __future__ import annotations

import os
import signal
import sys
import time
from collections.abc import Mapping
from pathlib import Path

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.workspace import ORCHESTRA_STORE_ENV
from orchestra.conductor.dev.confine import service_policy, wrap_service
from orchestra.conductor.dev.paths import service_cwd
from orchestra.conductor.dev.runtime import (
    IDENTITY_WAIT,
    RESET_MARKER,
    allocate_port,
    expand_argv,
    service_environment,
    service_values,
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
    read_policy,
    write_metadata,
)
from orchestra.config.project_config import (
    DevConfig,
    DevReadiness,
    DevReadinessKind,
    DevService,
    load_project_config,
)
from orchestra.tools.cli_tool import (
    OWNER_ENV,
    CliTool,
    ProcessHandle,
    identity_matches,
    loopback_http_ready,
    loopback_tcp_ready,
    owned_processes,
    try_signal_owned_group,
    try_signal_owned_process,
)
from orchestra.tools.sandbox import SandboxPolicy

_PORT_ATTEMPTS = 5
_POLL = 0.1
_LOG_CONTEXT = 40
_STOPPED = "startup was stopped"
_PREPARE_TIMEOUT = 1800.0


class Supervisor:
    def __init__(self, root: Path) -> None:
        self._root = root
        self._handles: dict[str, ProcessHandle] = {}
        self._stopping = False
        self._confine = False
        self._policy: SandboxPolicy | None = None
        self._marker = os.environ.get(OWNER_ENV, "")

    def run(self) -> int:
        signal.signal(signal.SIGTERM, self._request_stop)
        signal.signal(signal.SIGINT, self._request_stop)
        metadata = self._owned_metadata()
        if metadata is None:
            return 1
        worktree = Path(str(metadata["worktree"]))
        config = _load_config(self._root, worktree)
        if config is None:
            self._fail("missing [dev] configuration")
            return 1
        self._confine = metadata.get("confine") is True
        error = self._start_services(worktree, config, metadata)
        if error and error != _STOPPED:
            self._rollback(error)
            return 1
        if not error:
            self._monitor(config)
        self._shutdown()
        return 0

    def _owned_metadata(self) -> JsonObject | None:
        with metadata_lock(self._root):
            metadata = read_metadata(self._root)
            if metadata is None or not self._owns(metadata):
                return None
            recorded = parse_identity(metadata.get("supervisor"))
            if recorded is None or recorded.pid != os.getpid() or recorded.marker != self._marker:
                return None
            return metadata

    def _owns(self, metadata: JsonObject) -> bool:
        return bool(self._marker) and metadata.get("marker") == self._marker

    def _current(self) -> JsonObject | None:
        current = read_metadata(self._root)
        if current is None or not self._owns(current):
            return None
        return dict(current)

    def _request_stop(self, _signum: int, _frame: object) -> None:
        self._stopping = True

    def _stop_requested(self) -> bool:
        return self._stopping or (self._root / STOP_NAME).exists()

    def _start_services(self, worktree: Path, config: DevConfig, metadata: JsonObject) -> str:
        marker = self._marker
        seed = str(metadata.get("seed", config.seed))
        urls: dict[str, str] = {}
        started: dict[str, JsonValue] = {}
        if self._confine:
            outputs = metadata.get("outputs")
            approved = [str(item) for item in outputs] if isinstance(outputs, list) else None
            self._policy = service_policy(worktree, self._root, config, approved)
        for name in _order(config):
            if self._stop_requested():
                return _STOPPED
            service = config.services[name]
            log_path = self._root / LOG_DIR / f"{name}.log"
            if service.prepare:
                started[name] = {"health": "preparing", "url": "", "log": str(log_path)}
                if not self._write_progress(started, urls, config, state="starting"):
                    return _STOPPED
            prepare_error = self._prepare(worktree, service, seed)
            if self._stop_requested():
                return _STOPPED
            if prepare_error:
                started[name] = {"health": "failed", "url": "", "log": str(log_path)}
                self._write_progress(started, urls, config, state="starting")
                return prepare_error
            last_error = ""
            handle: ProcessHandle | None = None
            port = 0
            url = ""
            for _attempt in range(_PORT_ATTEMPTS):
                port = allocate_port()
                url = f"http://127.0.0.1:{port}/"
                env = service_environment(
                    worktree=worktree,
                    root=self._root,
                    service=service,
                    port=port,
                    seed=seed,
                    urls=urls,
                )
                child_env = _child_env(env)
                values = service_values(self._root, service_cwd(worktree, service.cwd), port, seed)
                argv = expand_argv(service.argv, values)
                if self._policy is not None:
                    argv = wrap_service(argv, self._policy)
                    child_env = {**child_env, **self._policy.env}
                log_fd = open_private_log(log_path)
                try:
                    handle = CliTool(worktree).start_process(
                        argv,
                        cwd=service_cwd(worktree, service.cwd),
                        env=child_env,
                        stdout=log_fd,
                        stderr=log_fd,
                        owner_marker=f"{marker}:{name}",
                    )
                finally:
                    os.close(log_fd)
                launched = handle.verified_identity(IDENTITY_WAIT)
                if launched is None and handle.returncode is None:
                    self._stop_handle(handle)
                    return f"service {name} started without a verified identity"
                pending: dict[str, JsonValue] = {
                    "health": "starting",
                    "url": url,
                    "port": port,
                    "log": str(log_path),
                }
                if launched is not None:
                    pending["identity"] = identity_json(launched)
                started[name] = pending
                if not self._write_progress(started, urls, config, state="starting"):
                    self._stop_handle(handle)
                    return _STOPPED
                ready_error = self._wait_ready(
                    worktree, service, handle, port, log_path, values, child_env
                )
                if ready_error == _STOPPED:
                    self._stop_handle(handle)
                    return _STOPPED
                if ready_error:
                    last_error = ready_error
                    self._stop_handle(handle)
                    handle = None
                    tail = read_log_tail(log_path, limit=_LOG_CONTEXT).lower()
                    bind_race = (
                        "address already in use" in last_error.lower()
                        or "address already in use" in tail
                        or "errno 98" in tail
                    )
                    if not bind_race:
                        break
                    continue
                break
            if handle is None:
                started[name] = {
                    "health": "failed",
                    "url": url,
                    "port": port,
                    "log": str(self._root / LOG_DIR / f"{name}.log"),
                }
                self._write_progress(started, urls, config, state="starting")
                return f"service {name} failed: {last_error}"
            identity = handle.verified_identity(IDENTITY_WAIT)
            if identity is None:
                self._stop_handle(handle)
                return f"service {name} started without a verified identity"
            self._handles[name] = handle
            urls[name] = url
            started[name] = {
                "health": "healthy",
                "url": url,
                "port": port,
                "log": str(self._root / LOG_DIR / f"{name}.log"),
                "identity": identity_json(identity),
            }
            if not self._write_progress(started, urls, config, state="starting"):
                return _STOPPED
        preview = _preview_url(config, urls)
        with metadata_lock(self._root):
            updated = self._current()
            if updated is None or self._stop_requested():
                return _STOPPED
            updated["state"] = "healthy"
            updated["preview_url"] = preview
            updated["services"] = started
            updated["error"] = ""
            updated["last_activity"] = time.time()
            write_metadata(self._root, updated)
        return ""

    def _prepare(self, worktree: Path, service: DevService, seed: str) -> str:
        if not service.prepare:
            return ""
        env = _child_env(
            {
                "ORCHESTRA_DEV_WORKTREE": str(worktree),
                "ORCHESTRA_DEV_SERVICE": service.name,
                "ORCHESTRA_DEV_DATA": str(self._root / DATA_DIR),
                "ORCHESTRA_DEV_TMP": str(self._root / TMP_DIR),
                "ORCHESTRA_DEV_SEED": seed,
            }
        )
        argv = expand_argv(
            service.prepare,
            {
                "data": str(self._root / DATA_DIR),
                "tmp": str(self._root / TMP_DIR),
                "cwd": str(service_cwd(worktree, service.cwd)),
                "seed": seed,
            },
        )
        command = argv
        if self._policy is not None:
            command = wrap_service(argv, self._policy)
            env = {**env, **self._policy.env}
        log_path = self._root / LOG_DIR / f"{service.name}.log"
        log_fd = open_private_log(log_path)
        try:
            handle = CliTool(worktree).start_process(
                command,
                cwd=worktree,
                env=env,
                stdout=log_fd,
                stderr=log_fd,
                owner_marker=f"{self._marker}:{service.name}",
            )
        finally:
            os.close(log_fd)
        deadline = time.time() + _PREPARE_TIMEOUT
        while handle.returncode is None:
            if self._stop_requested():
                self._stop_handle(handle)
                return _STOPPED
            if time.time() >= deadline:
                self._stop_handle(handle)
                tail = read_log_tail(log_path, limit=_LOG_CONTEXT)
                return f"service {service.name} preparation timed out: {tail}"
            time.sleep(0.05)
        if handle.returncode != 0:
            tail = read_log_tail(log_path, limit=_LOG_CONTEXT)
            return f"service {service.name} preparation failed: {tail}"
        return ""

    def _wait_ready(
        self,
        worktree: Path,
        service: DevService,
        handle: ProcessHandle,
        port: int,
        log_path: Path,
        values: Mapping[str, str],
        env: Mapping[str, str],
    ) -> str:
        deadline = time.time() + service.readiness.timeout
        readiness = service.readiness
        probe_argv = expand_argv(readiness.argv, values)
        if probe_argv and self._policy is not None:
            probe_argv = wrap_service(probe_argv, self._policy)
        while time.time() < deadline:
            if self._stop_requested():
                return _STOPPED
            if handle.returncode is not None:
                tail = read_log_tail(log_path, limit=_LOG_CONTEXT)
                return f"service {service.name} exited with {handle.returncode}: {tail}"
            if readiness.kind == "tcp":
                ready = loopback_tcp_ready(port)
            elif readiness.kind == "http":
                ready = loopback_http_ready(port, readiness.path)
            else:
                ready = self._probe(worktree, service, probe_argv, env, log_path, deadline)
            if ready:
                return ""
            time.sleep(0.05)
        if self._stop_requested():
            return _STOPPED
        tail = read_log_tail(log_path, limit=_LOG_CONTEXT)
        return f"service {service.name} readiness timed out: {tail}"

    def _probe(
        self,
        worktree: Path,
        service: DevService,
        argv: list[str],
        env: Mapping[str, str],
        log_path: Path,
        deadline: float,
    ) -> bool:
        log_fd = open_private_log(log_path)
        try:
            probe = CliTool(worktree).start_process(
                argv,
                cwd=service_cwd(worktree, service.cwd),
                env=env,
                stdout=log_fd,
                stderr=log_fd,
                owner_marker=f"{self._marker}:{service.name}",
            )
        finally:
            os.close(log_fd)
        while probe.returncode is None:
            if self._stop_requested() or time.time() >= deadline:
                probe.kill_group()
                probe.wait()
                return False
            time.sleep(0.02)
        return probe.returncode == 0

    def _monitor(self, config: DevConfig) -> None:
        while not self._stopping:
            if (self._root / STOP_NAME).exists():
                return
            metadata = self._current()
            if metadata is None:
                return
            idle = metadata.get("idle_timeout")
            last = metadata.get("last_activity")
            if (
                type(idle) is int
                and isinstance(last, (int, float))
                and time.time() - float(last) >= idle
            ):
                return
            services = metadata.get("services")
            if isinstance(services, dict):
                changed = False
                for name, handle in self._handles.items():
                    if handle.returncode is None:
                        continue
                    item = services.get(name)
                    if isinstance(item, dict) and item.get("health") != "failed":
                        changed = True
                        break
                if changed:
                    with metadata_lock(self._root):
                        updated_metadata = self._current()
                        if updated_metadata is None:
                            return
                        current_services = updated_metadata.get("services")
                        service_records = (
                            dict(current_services) if isinstance(current_services, dict) else {}
                        )
                        for name, handle in self._handles.items():
                            if handle.returncode is None:
                                continue
                            item = service_records.get(name)
                            if isinstance(item, dict):
                                updated = dict(item)
                                updated["health"] = "failed"
                                service_records[name] = updated
                        updated_metadata["services"] = service_records
                        updated_metadata["state"] = "failed"
                        updated_metadata["error"] = "a service exited"
                        write_metadata(self._root, updated_metadata)
            time.sleep(_POLL)
        _ = config

    def _rollback(self, error: str) -> None:
        self._stop_handles()
        self._fail(error)

    def _shutdown(self) -> None:
        self._stop_handles()
        with metadata_lock(self._root):
            updated = self._current()
            if updated is None:
                return
            updated["state"] = "stopped"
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
            write_metadata(self._root, updated)
            stop = self._root / STOP_NAME
            if stop.exists():
                stop.unlink()

    def _stop_handles(self) -> None:
        for handle in self._handles.values():
            self._stop_handle(handle)
        self._handles.clear()
        reset_prefix = f"{self._marker}:{RESET_MARKER}:"
        for identity in owned_processes(self._marker):
            if not identity.marker.startswith(reset_prefix):
                try_signal_owned_process(identity, signal.SIGKILL)

    def _stop_handle(self, handle: ProcessHandle) -> None:
        identity = handle.identity
        if identity is not None and identity_matches(identity):
            problem = try_signal_owned_group(identity, signal.SIGTERM)
            if problem:
                handle.terminate_group()
        else:
            handle.terminate_group()
        deadline = time.time() + 3
        while time.time() < deadline and handle.returncode is None:
            time.sleep(0.05)
        if handle.returncode is None:
            if identity is not None and identity_matches(identity):
                problem = try_signal_owned_group(identity, signal.SIGKILL)
                if problem:
                    handle.kill_group()
            else:
                handle.kill_group()
            handle.wait(timeout=2)

    def _write_progress(
        self,
        started: Mapping[str, JsonValue],
        urls: Mapping[str, str],
        config: DevConfig,
        *,
        state: str,
    ) -> bool:
        with metadata_lock(self._root):
            updated = self._current()
            if updated is None:
                return False
            updated["state"] = state
            updated["services"] = dict(started)
            updated["preview_url"] = _preview_url(config, urls)
            write_metadata(self._root, updated)
            return True

    def _fail(self, error: str) -> None:
        with metadata_lock(self._root):
            updated = self._current()
            if updated is None:
                return
            updated["state"] = "failed"
            updated["error"] = error
            write_metadata(self._root, updated)


def _order(config: DevConfig) -> tuple[str, ...]:
    ordered: list[str] = []
    seen: set[str] = set()

    def walk(name: str) -> None:
        if name in seen:
            return
        for dependency in config.services[name].depends_on:
            walk(dependency)
        seen.add(name)
        ordered.append(name)

    for name in config.services:
        walk(name)
    return tuple(ordered)


def _preview_url(config: DevConfig, urls: Mapping[str, str]) -> str:
    if config.preview is not None:
        return urls.get(config.preview, "")
    if not urls:
        return ""
    return next(iter(urls.values()))


def _readiness_kind(value: object) -> DevReadinessKind | None:
    if value == "tcp":
        return "tcp"
    if value == "http":
        return "http"
    if value == "command":
        return "command"
    return None


def _load_config(root: Path, worktree: Path) -> DevConfig | None:
    policy = read_policy(root)
    if policy is not None:
        return _config_from_policy(policy)
    return load_project_config(worktree).dev


def _config_from_policy(policy: JsonObject) -> DevConfig | None:
    services_value = policy.get("services")
    if not isinstance(services_value, dict) or not services_value:
        return None
    services: dict[str, DevService] = {}
    for name, item in services_value.items():
        if not isinstance(item, dict):
            return None
        argv = item.get("argv")
        cwd = item.get("cwd")
        depends = item.get("depends_on")
        prepare = item.get("prepare")
        readiness = item.get("readiness")
        if (
            not isinstance(argv, list)
            or not all(isinstance(part, str) for part in argv)
            or not isinstance(cwd, str)
            or not isinstance(depends, list)
            or not all(isinstance(part, str) for part in depends)
            or not isinstance(prepare, list)
            or not all(isinstance(part, str) for part in prepare)
            or not isinstance(readiness, dict)
        ):
            return None
        kind = readiness.get("kind")
        timeout = readiness.get("timeout")
        path = readiness.get("path")
        ready_argv = readiness.get("argv")
        ready_kind = _readiness_kind(kind)
        if ready_kind is None or type(timeout) is not int:
            return None
        if not isinstance(path, str) or not isinstance(ready_argv, list):
            return None
        if not all(isinstance(part, str) for part in ready_argv):
            return None
        services[name] = DevService(
            name,
            tuple(str(part) for part in argv),
            cwd,
            tuple(str(part) for part in depends),
            DevReadiness(
                ready_kind,
                timeout,
                path,
                tuple(str(part) for part in ready_argv),
            ),
            tuple(str(part) for part in prepare),
        )
    idle = policy.get("idle_timeout")
    seed = policy.get("seed")
    preview = policy.get("preview")
    if type(idle) is not int or not isinstance(seed, str):
        return None
    if preview is not None and not isinstance(preview, str):
        return None
    return DevConfig(idle, seed, preview, services)


def _child_env(extra: Mapping[str, str]) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("CANON_", "ORCHESTRA_DEV_"))
        and key
        not in {
            "ORCHESTRA_JOB",
            ORCHESTRA_STORE_ENV,
            "ORCHESTRA_PINNED_CODE",
            "ORCHESTRA_PROCESS_TREE",
            "ORCHESTRA_PROCESS_OWNER",
            "UV_PROJECT_ENVIRONMENT",
            "VIRTUAL_ENV",
        }
    }
    env.update(extra)
    return env


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: python -m orchestra.conductor.dev.supervisor ENV_DIR", file=sys.stderr)
        return 2
    return Supervisor(Path(args[0])).run()


if __name__ == "__main__":
    raise SystemExit(main())

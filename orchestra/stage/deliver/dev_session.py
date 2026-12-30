"""Parent-owned preview sessions for sandboxed edit jobs."""

from __future__ import annotations

import json
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.conductor.agents.types import ToolMode
from orchestra.conductor.dev.channel import (
    ChannelError,
    JobChannel,
    JobPeers,
    env_for,
    issue_client,
    prompt_text,
)
from orchestra.conductor.dev.confine import capture_outputs
from orchestra.conductor.dev.paths import AssignedWorktree, PathError
from orchestra.conductor.dev.runtime import DevRuntime
from orchestra.conductor.dev.store import remove_tree
from orchestra.config.project_config import (
    DevConfig,
    ProjectConfigError,
    load_project_config,
    load_project_config_at_revision,
)
from orchestra.tools.errors import OrchestraError
from orchestra.tools.sandbox import probe_sandbox


class SessionError(OrchestraError, RuntimeError):
    """A delivery preview session cannot start or serve a request."""


class JobDevSession:
    def __init__(
        self,
        job_id: str,
        trees: Sequence[Path],
        *,
        tools: ToolMode,
        trusted_base: str | None,
        require_confine: bool,
    ) -> None:
        self._job_id = job_id
        self._trees = tuple(path.resolve() for path in trees)
        self._tools = tools
        self._trusted_base = trusted_base
        self._require_confine = require_confine
        self._configs: dict[Path, DevConfig] = {}
        self._assigned: dict[Path, tuple[AssignedWorktree, tuple[str, ...], str]] = {}
        self._directory: Path | None = None
        self._channel: JobChannel | None = None
        self._client: Path | None = None
        self._peers = JobPeers()
        self._started: set[Path] = set()
        self._closed = False

    @property
    def active(self) -> bool:
        return self._client is not None

    def open(self) -> None:
        if self._tools != "edit":
            return
        try:
            configs = self._load_configs()
        except (ProjectConfigError, PathError) as error:
            raise SessionError(str(error)) from error
        if not configs:
            return
        self._configs = configs
        directory = Path(tempfile.mkdtemp(prefix="odv-"))
        socket_path = directory / "dev.sock"
        client = issue_client(directory, socket_path)
        channel = JobChannel(socket_path, self._peers, self._handle)
        channel.start()
        self._directory = directory
        self._channel = channel
        self._client = client

    @property
    def peers(self) -> JobPeers | None:
        return self._peers if self.active else None

    def prompt(self, prompt: str) -> str:
        if self._client is None:
            return prompt
        return prompt.rstrip() + "\n\n" + prompt_text(self._client) + "\n"

    def environment(self) -> Mapping[str, str]:
        if self._client is None or self._directory is None:
            return {}
        return env_for(self._client, self._directory / "dev.sock")

    def writable_paths(self) -> tuple[Path, ...]:
        if self._directory is None:
            return ()
        return (self._directory,)

    def close(self) -> tuple[str, ...]:
        failures: list[str] = []
        self._closed = True
        if self._channel is not None:
            try:
                self._channel.close()
            except OSError as error:
                failures.append(f"{self._directory}: {error}")
            self._channel = None
        for tree in self._trees:
            if tree not in self._started and tree not in self._configs:
                continue
            if tree not in self._configs:
                continue
            try:
                self._runtime(tree).release()
            except (OrchestraError, OSError, ValueError) as error:
                failures.append(f"{tree}: {error}")
        if self._directory is not None:
            try:
                remove_tree(self._directory)
            except OSError as error:
                failures.append(f"{self._directory}: {error}")
            self._directory = None
        self._client = None
        return tuple(failures)

    def reject_read_only(self) -> None:
        if self._tools == "read-only":
            raise ChannelError("read-only jobs cannot start a preview")

    def _handle(self, op: str, service: str | None) -> JsonObject:
        if self._tools != "edit":
            raise ChannelError("read-only jobs cannot control a preview")
        if self._closed:
            raise ChannelError("this job preview session is closed")
        if self._require_confine and op in {"up", "reset"}:
            probe = probe_sandbox()
            if not probe.available:
                raise SessionError(probe.reason or "required preview confinement is unavailable")
        results: list[JsonValue] = []
        for tree in self._trees:
            if tree not in self._configs:
                continue
            runtime = self._runtime(tree)
            refusal = self._assigned[tree][2]
            if refusal and op in {"up", "reset"}:
                raise SessionError(refusal)
            if op == "up":
                status = runtime.up()
                if self._closed:
                    runtime.release()
                    raise ChannelError("this job preview session is closed")
                self._started.add(tree)
                results.append(_json_object(status.as_json()))
            elif op == "status":
                results.append(_json_object(runtime.status().as_json()))
            elif op == "logs":
                chunks = runtime.logs(service)
                results.append(_json_object({"logs": [chunk.as_json() for chunk in chunks]}))
            elif op == "reset":
                status = runtime.reset()
                if self._closed:
                    runtime.release()
                    raise ChannelError("this job preview session is closed")
                self._started.add(tree)
                results.append(_json_object(status.as_json()))
            elif op == "down":
                results.append(_json_object(runtime.down().as_json()))
            else:
                raise ChannelError("unsupported preview operation")
        if not results:
            raise ChannelError("this job has no assigned preview")
        payload: JsonObject = {"ok": True, "results": results}
        if len(results) == 1:
            payload["result"] = results[0]
        return payload

    def _runtime(self, tree: Path) -> DevRuntime:
        assigned, outputs, _refusal = self._assigned[tree]
        return DevRuntime(
            assigned.path,
            owner=f"job:{self._job_id}",
            confine=True,
            config=self._configs[tree],
            assigned=assigned,
            outputs=outputs,
        )

    def _load_configs(self) -> dict[Path, DevConfig]:
        found: dict[Path, DevConfig] = {}
        for tree in self._trees:
            config = _trusted_dev(tree, self._trusted_base)
            if config is not None:
                assigned = AssignedWorktree.capture(tree)
                if any(other.path == assigned.path for other, *_ in self._assigned.values()):
                    continue
                outputs, refusal = capture_outputs(assigned.path, config)
                self._assigned[tree] = (assigned, outputs, refusal)
                found[tree] = config
        return found


def _json_object(value: object) -> JsonObject:
    loaded = json.loads(json.dumps(value))
    if not isinstance(loaded, dict):
        raise SessionError("preview result must be a JSON object")
    parsed: JsonObject = {}
    for key, item in loaded.items():  # pyright: ignore[reportUnknownVariableType]  # json.loads keys and values stay unknown until validated.
        if not isinstance(key, str):
            raise SessionError("preview result must be a JSON object")
        parsed[key] = item
    return parsed


def _trusted_dev(tree: Path, base: str | None) -> DevConfig | None:
    loaded = load_project_config_at_revision(tree, base) if base else load_project_config(tree)
    return loaded.dev

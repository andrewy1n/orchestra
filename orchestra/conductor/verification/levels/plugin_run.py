"""Run a plugin check under its time limit."""

from __future__ import annotations

import json
import os
import signal
import sys
import threading
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import FrameType
from typing import ClassVar

from orchestra.canon.extensions import resolve_plugin
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.config.project_config import CheckSpec, ProjectConfig
from orchestra.tools import CliTool, pinned_code
from orchestra.tools.errors import OrchestraError
from orchestra.tuner.plugins.api import BuiltinPlugin, EarlierResult, PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult, validate_technique_result

_WORKER = "orchestra.conductor.verification.levels.plugin_worker"
_WORKER_MARGIN_SECONDS = 60


class PluginTimeout(BaseException):
    pass


class PluginProcessError(OrchestraError, RuntimeError):
    """A plugin check failed in its own process."""


@dataclass(frozen=True)
class PluginRun:
    config: ProjectConfig
    kind: str | None = None
    domain: str | None = None
    base: str | None = None
    phase: str = ""
    earlier: EarlierResult | None = None
    live_output: Path | None = None


@dataclass(frozen=True)
class PluginRequest:
    root: Path
    check_id: str
    plugin_id: str
    revision: str
    kind: str | None
    domain: str | None
    base: str | None
    phase: str
    earlier: EarlierResult | None = None
    live_output: Path | None = None

    def to_json(self) -> JsonObject:
        return {
            "root": str(self.root),
            "check_id": self.check_id,
            "plugin_id": self.plugin_id,
            "revision": self.revision,
            "kind": self.kind,
            "domain": self.domain,
            "base": self.base,
            "phase": self.phase,
            "earlier": None
            if self.earlier is None
            else {
                "record_id": self.earlier.record_id,
                "revision": self.earlier.revision,
                "output": self.earlier.output,
            },
            "live_output": None if self.live_output is None else str(self.live_output),
        }


def request_from_json(text: str) -> PluginRequest:
    raw: JsonValue = json.loads(text)
    if not isinstance(raw, dict):
        raise PluginProcessError("plugin request is not a JSON object")
    fields = raw

    def optional(key: str) -> str | None:
        value = fields.get(key)
        if value is not None and not isinstance(value, str):
            raise PluginProcessError(f"plugin request has an invalid {key}")
        return value

    def required(key: str) -> str:
        value = optional(key)
        if value is None:
            raise PluginProcessError(f"plugin request has no {key}")
        return value

    def earlier_result() -> EarlierResult | None:
        value = fields.get("earlier")
        if value is None:
            return None
        if isinstance(value, dict):
            record_id, revision = value.get("record_id"), value.get("revision")
            output = value.get("output")
            if (
                isinstance(record_id, str)
                and isinstance(revision, str)
                and isinstance(output, dict)
            ):
                return EarlierResult(record_id, revision, output)
        raise PluginProcessError("plugin request has an invalid earlier")

    live_output = optional("live_output")
    return PluginRequest(
        Path(required("root")),
        required("check_id"),
        required("plugin_id"),
        required("revision"),
        optional("kind"),
        optional("domain"),
        optional("base"),
        required("phase"),
        earlier_result(),
        None if live_output is None else Path(live_output),
    )


@contextmanager
def _deadline(seconds: int) -> Generator[None]:
    def expire(signum: int, frame: FrameType | None) -> None:
        raise PluginTimeout

    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _context(root: Path, revision: str, invocation: PluginRun) -> PluginContext:
    context = PluginContext(
        root=root,
        stage="phase",
        revision=revision,
        kind=invocation.kind,
        domain=invocation.domain,
        phase=invocation.phase,
        earlier_result=invocation.earlier,
        live_output=invocation.live_output,
    )
    if invocation.base:
        context = replace(context, base_revision=invocation.base)
    if revision:
        context = replace(context, phase_head=revision)
    return context


def invoke(
    root: Path, check: CheckSpec, plugin_id: str, revision: str, invocation: PluginRun
) -> TechniqueResult:
    factory = resolve_plugin("tuner.verify", plugin_id).load()
    if not callable(factory):
        raise ValueError(f"plugin {plugin_id} is not constructible")
    plugin = factory()
    if not isinstance(plugin, BuiltinPlugin):
        raise ValueError(f"plugin {plugin_id} has no run method")
    plugin.validate_config(invocation.config)
    if getattr(plugin, "requires_calibration", False) and (
        invocation.kind is None or invocation.domain is None
    ):
        raise ValueError(
            f"plugin check {check.id} needs the phase kind and domain; run it with --phase "
            "for a phase that has an effort and a blueprint"
        )
    context = _context(root, revision, invocation)
    with _deadline(check.timeout):
        return validate_technique_result(plugin, plugin.run(invocation.config, context))


class _PluginProcess(CliTool):
    executable: ClassVar[str] = sys.executable


def _invoke_in_process(
    root: Path, check: CheckSpec, plugin_id: str, revision: str, invocation: PluginRun
) -> TechniqueResult:
    request = PluginRequest(
        root.resolve(),
        check.id,
        plugin_id,
        revision,
        invocation.kind,
        invocation.domain,
        invocation.base,
        invocation.phase,
        invocation.earlier,
        invocation.live_output,
    )
    with TemporaryDirectory(prefix="orchestra-plugin-") as scratch:
        directory = Path(scratch)
        (directory / "request.json").write_text(json.dumps(request.to_json()), encoding="utf-8")
        argv = pinned_code.module_argv(pinned_code.pinned_path(), _WORKER, [scratch])
        tool = _PluginProcess(
            root, timeout=check.timeout + _WORKER_MARGIN_SECONDS, env=dict(os.environ)
        )
        attempt = tool.attempt_tree(argv[1:], None)
        if attempt.timed_out:
            raise PluginTimeout
        result = directory / "result.json"
        if attempt.returncode != 0 or not result.is_file():
            raise PluginProcessError(
                f"plugin process exited with code {attempt.returncode}: "
                f"{attempt.stderr.strip()[-1000:]}"
            )
        answer: JsonValue = json.loads(result.read_text(encoding="utf-8"))
    if not isinstance(answer, dict):
        raise PluginProcessError("plugin result is not a JSON object")
    if answer.get("timed_out") is True:
        raise PluginTimeout
    error = answer.get("error")
    if isinstance(error, str):
        raise PluginProcessError(error)
    verdict, output = answer.get("verdict"), answer.get("output")
    if verdict not in ("pass", "fail", "error", "skip") or not isinstance(output, dict):
        raise PluginProcessError("plugin result has no verdict or output")
    return TechniqueResult(verdict, output)


def run_plugin(
    root: Path, check: CheckSpec, plugin_id: str, revision: str, invocation: PluginRun
) -> TechniqueResult:
    """Run a plugin check; off the main thread it gets its own process.

    The time limit uses SIGALRM, which Python delivers only to the main thread.
    """
    if threading.current_thread() is threading.main_thread():
        return invoke(root, check, plugin_id, revision, invocation)
    return _invoke_in_process(root, check, plugin_id, revision, invocation)

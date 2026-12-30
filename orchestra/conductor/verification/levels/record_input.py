"""Run an input plugin check on a text and write its check-run."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.extensions import resolve_plugin
from orchestra.canon.project import Project, Record
from orchestra.conductor.verification.levels.records import new_check_run, write_check_runs
from orchestra.config.project_config import load_project_config
from orchestra.tuner.plugins.api import BuiltinPlugin, PluginContext
from orchestra.tuner.plugins.technique import validate_technique_result


@dataclass(frozen=True)
class RecordedInput:
    record: Record
    passed: bool


def record_input_check(
    root: Path,
    *,
    check_id: str,
    trigger: str,
    revision: str,
    text: str,
    phase: str,
    effort: str,
    open_project: Callable[[], Project],
) -> RecordedInput:
    config = load_project_config(root)
    check = config.checks.get(check_id)
    if check is None:
        raise ValueError(f"unknown check: {check_id}")
    if check.plugin is None:
        raise ValueError(f"check {check_id} is not an input plugin")
    levels = tuple(
        level.name
        for level in config.levels.values()
        if level.trigger == trigger and check.id in level.checks
    )
    if not levels:
        raise ValueError(f"check {check_id} is in no level bound to {trigger}")
    factory = resolve_plugin("tuner.verify", check.plugin).load()
    if not callable(factory):
        raise ValueError(f"plugin {check.plugin} is not constructible")
    plugin = factory()
    if not isinstance(plugin, BuiltinPlugin):
        raise ValueError(f"plugin {check.plugin} has no run method")
    plugin.validate_config(config)
    technique = validate_technique_result(
        plugin,
        plugin.run(
            config,
            PluginContext(
                root=root,
                stage="phase",
                revision=revision,
                kind=None,
                domain=None,
                reviewer_output=text,
            ),
        ),
    )
    passed = technique.verdict == "pass"
    body = technique.output.get("reviewer_output")
    if not isinstance(body, str):
        raise ValueError(f"plugin {check.plugin} returned no reviewer_output to record")
    run = new_check_run(
        phase=phase,
        effort=effort,
        check=check,
        trigger=trigger,
        levels=levels,
        revision=revision,
        result="pass" if passed else "fail",
        body=body,
    )
    (record,) = write_check_runs(open_project(), [run])
    return RecordedInput(record, passed)

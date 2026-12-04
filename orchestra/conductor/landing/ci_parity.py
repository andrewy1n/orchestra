from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TypeGuard

import yaml

from orchestra.canon.project_config import ProjectConfig, ProjectConfigError, load_project_config

SETUP_UV = "astral-sh/setup-uv"
SINGLE_CHECK = "uv run orchestra levels run --check"
LAND_TRIGGER = "land"


def _is_mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, Mapping)


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _mapping(value: object, where: str) -> Mapping[object, object]:
    if not _is_mapping(value):
        raise ValueError(f"{where} is not a mapping")
    return value


def _steps(workflow_text: str) -> list[Mapping[object, object]]:
    data = _mapping(yaml.safe_load(workflow_text), "workflow")
    jobs = _mapping(data.get("jobs"), "jobs")
    steps: list[Mapping[object, object]] = []
    for name, job in jobs.items():
        raw = _mapping(job, f"job {name}").get("steps", [])
        if not _is_list(raw):
            raise ValueError(f"steps of job {name} is not a list")
        steps.extend(_mapping(step, f"step in job {name}") for step in raw)
    return steps


def _land_commands(config: ProjectConfig) -> dict[str, set[str]]:
    commands: dict[str, set[str]] = {}
    for level in config.levels.values():
        if level.trigger != LAND_TRIGGER:
            continue
        for check_id in level.checks:
            command = config.checks[check_id].command
            if command is not None:
                lines = commands.setdefault(command.strip(), set())
                if not config.checks[check_id].sarif:
                    lines.add(command.strip())
                lines.add(f"{SINGLE_CHECK} {check_id}")
    return commands


def workflow_problems(workflow_text: str, config: ProjectConfig) -> list[str]:
    try:
        steps = _steps(workflow_text)
    except (ValueError, yaml.YAMLError) as error:
        return [f"workflow is unreadable: {error}"]
    commands = _land_commands(config)
    covering = {line for lines in commands.values() for line in lines}
    ci_only = {entry.run.strip() for entry in config.ci.only}
    found: list[str] = []
    seen: set[str] = set()
    for step in steps:
        run = step.get("run")
        if run is not None:
            if not isinstance(run, str):
                found.append(f"run is not text: {run!r}")
            else:
                line = run.strip()
                seen.add(line)
                if line not in covering and line not in ci_only:
                    found.append(f"CI runs a line no check or ci.only entry names: {line}")
        uses = step.get("uses")
        if isinstance(uses, str) and uses.startswith(SETUP_UV):
            options = _mapping(step.get("with", {}), "with")
            version = options.get("python-version")
            if str(version) != config.ci.python:
                found.append(
                    f"python-version {version} differs from configured ci.python {config.ci.python}"
                )
    found.extend(
        f"land check command has no CI run line: {command}"
        for command, lines in sorted(commands.items())
        if not lines & seen
    )
    found.extend(
        f"stale ci.only entry matches no run line: {entry.run}"
        for entry in config.ci.only
        if entry.run.strip() not in seen
    )
    return found


def problems(root: Path) -> list[str]:
    try:
        config = load_project_config(root)
    except ProjectConfigError as error:
        return [f"project config is invalid: {error}"]
    if not config.ci.workflow:
        return ["ci.workflow is not configured"]
    if not config.ci.python:
        return ["ci.python is not configured"]
    try:
        text = (root / config.ci.workflow).read_text(encoding="utf-8")
    except OSError as error:
        return [f"workflow is unreadable: {error}"]
    return workflow_problems(text, config)

from __future__ import annotations

import shlex
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeGuard

import yaml

from orchestra.config.project_config import (
    CI_WORKFLOW_TRIGGERS,
    ProjectConfig,
    load_project_config,
)

SETUP_UV = "astral-sh/setup-uv"
SINGLE_CHECK = "uv run orchestra levels run --check"
LEVEL_RUN = "uv run orchestra levels run --level"
LAND_TRIGGER = "land"


@dataclass
class _Scan:
    problems: list[str] = field(default_factory=list[str])
    lines: set[str] = field(default_factory=set[str])
    levels: set[str] = field(default_factory=set[str])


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


def _land_checks(config: ProjectConfig) -> tuple[str, ...]:
    return tuple(
        check_id
        for level in config.levels.values()
        if level.trigger == LAND_TRIGGER
        for check_id in level.checks
    )


def _commands(config: ProjectConfig, check_ids: Iterable[str]) -> dict[str, set[str]]:
    commands: dict[str, set[str]] = {}
    for check_id in check_ids:
        command = config.checks[check_id].command
        if command is not None:
            lines = commands.setdefault(command.strip(), set())
            if not config.checks[check_id].sarif:
                lines.add(command.strip())
            lines.add(f"{SINGLE_CHECK} {check_id}")
    return commands


def _level_run(line: str) -> tuple[str, bool] | None:
    if "\n" in line or not line.startswith(f"{LEVEL_RUN} "):
        return None
    lexer = shlex.shlex(line.removeprefix(LEVEL_RUN), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        words = list(lexer)
    except ValueError as error:
        raise ValueError(f"cannot parse run line {line}: {error}") from error
    if not words:
        return None
    flags_only = len(words) == 1 or words[1].startswith("-")
    chained = any(word and set(word) <= set(lexer.punctuation_chars) for word in words)
    return words[0], flags_only and not chained


def _scan(
    steps: list[Mapping[object, object]],
    config: ProjectConfig,
    *,
    path: str,
    land: bool,
    triggers: frozenset[str],
) -> _Scan:
    covering = (
        {
            line
            for lines in _commands(config, (*_land_checks(config), *config.ci.checks)).values()
            for line in lines
        }
        if land
        else set[str]()
    )
    ci_only = {entry.run.strip() for entry in config.ci.only}
    unnamed = (
        "CI runs a line no check or ci.only entry names"
        if land
        else f"{path} runs a line no level or ci.only entry names"
    )
    scan = _Scan()
    for step in steps:
        run = step.get("run")
        if run is not None:
            if not isinstance(run, str):
                scan.problems.append(f"run is not text: {run!r}")
            else:
                line = run.strip()
                scan.lines.add(line)
                level_run = _level_run(line) if triggers else None
                level = config.levels.get(level_run[0]) if level_run else None
                if level_run and level is None:
                    scan.problems.append(f"{path} runs an unknown level: {level_run[0]}")
                elif level_run and level and level_run[1] and level.trigger in triggers:
                    scan.levels.add(level.name)
                elif line not in covering and line not in ci_only:
                    scan.problems.append(f"{unnamed}: {line}")
        uses = step.get("uses")
        if land and isinstance(uses, str) and uses.startswith(SETUP_UV):
            options = _mapping(step.get("with", {}), "with")
            version = options.get("python-version")
            if str(version) != config.ci.python:
                scan.problems.append(
                    f"python-version {version} differs from configured ci.python {config.ci.python}"
                )
    return scan


def _missing_commands(config: ProjectConfig, seen: set[str]) -> list[str]:
    return [
        f"{source} check command has no CI run line: {command}"
        for source, check_ids in (("land", _land_checks(config)), ("ci", config.ci.checks))
        for command, lines in sorted(_commands(config, check_ids).items())
        if not lines & seen
    ]


def _stale_ci_only(config: ProjectConfig, seen: set[str]) -> list[str]:
    return [
        f"stale ci.only entry matches no run line: {entry.run}"
        for entry in config.ci.only
        if entry.run.strip() not in seen
    ]


def workflow_problems(workflow_text: str, config: ProjectConfig) -> list[str]:
    scan = _scan(
        _steps(workflow_text), config, path=config.ci.workflow, land=True, triggers=frozenset()
    )
    return [
        *scan.problems,
        *_missing_commands(config, scan.lines),
        *_stale_ci_only(config, scan.lines),
    ]


def _workflow_triggers(config: ProjectConfig) -> dict[Path, set[str]]:
    files: dict[Path, set[str]] = {Path(config.ci.workflow): set()}
    for trigger, path in config.ci.workflows.items():
        files.setdefault(Path(path), set()).add(trigger)
    return files


def _unrun_levels(config: ProjectConfig, scans: Mapping[Path, _Scan]) -> list[str]:
    found: list[str] = []
    for level in config.levels.values():
        if level.trigger not in CI_WORKFLOW_TRIGGERS:
            continue
        path = config.ci.workflows.get(level.trigger)
        if path is None:
            found.append(
                f"level {level.name} is bound to {level.trigger}, "
                "but ci.workflows names no workflow for that trigger"
            )
            continue
        scan = scans.get(Path(path))
        if scan is not None and level.name not in scan.levels:
            found.append(f"level {level.name} has no run line in {path}: {LEVEL_RUN} {level.name}")
    return found


def problems(root: Path) -> list[str]:
    config = load_project_config(root)
    if not config.ci.workflow:
        return ["ci.workflow is not configured"]
    if not config.ci.python:
        return ["ci.python is not configured"]
    land_path = Path(config.ci.workflow)
    found: list[str] = []
    scans: dict[Path, _Scan] = {}
    for path, triggers in _workflow_triggers(config).items():
        land = path == land_path
        if not land and not (root / path).is_file():
            found.append(f"cannot read workflow {path.as_posix()}: no such file")
            continue
        try:
            steps = _steps((root / path).read_text(encoding="utf-8"))
        except (OSError, ValueError, yaml.YAMLError) as error:
            if land:
                raise
            raise ValueError(f"cannot parse workflow {path.as_posix()}: {error}") from error
        scans[path] = _scan(
            steps, config, path=path.as_posix(), land=land, triggers=frozenset(triggers)
        )
        found.extend(scans[path].problems)
    seen = {line for scan in scans.values() for line in scan.lines}
    return [
        *found,
        *_missing_commands(config, scans[land_path].lines),
        *_unrun_levels(config, scans),
        *_stale_ci_only(config, seen),
    ]

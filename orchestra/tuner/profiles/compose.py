"""Turn discovered stacks into the text that extends orchestra.toml."""

from __future__ import annotations

import json
import re
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

from orchestra.canon.project_config import CONFIG_PATH, ProjectConfigError, load_project_config
from orchestra.tuner.profiles.contract import FirstLevel, ProfileError, ProposedCheck, Setup
from orchestra.tuner.profiles.discovery import Discovery

LEVEL_BUDGETS: tuple[tuple[FirstLevel, int], ...] = (
    ("commit", 120),
    ("task-close", 900),
    ("phase-verify", 3600),
    ("land", 3600),
)
_EARLY_LEVELS: tuple[FirstLevel, ...] = ("commit", "task-close", "phase-verify")
_PLACEHOLDER_RUNNER = ("false", "{tests}", "{report}")


CATALOG_EXISTS = f"{CONFIG_PATH} already declares [checks] or [levels]"


@dataclass(frozen=True)
class _Entry:
    check_id: str
    kind: str
    command: str
    directory: str


def compose(discovery: Discovery, existing: str | None) -> str:
    """Return ``existing`` followed by the proposed sections."""
    declared = _declared(existing or "")
    if _is_catalog(declared):
        raise ProfileError(CATALOG_EXISTS)
    checks = tuple(check for p in discovery.profiles for check in p.detection.checks)
    if not checks:
        reasons = "; ".join(f"{s.directory or '.'}: {s.reason}" for s in discovery.skipped)
        raise ProfileError(f"no check detected{f' ({reasons})' if reasons else ''}")
    sections: list[str] = []
    verify = declared.get("verify")
    if not (_is_table(verify) and "unit" in verify):
        sections.append(_runner_section(discovery))
    if "land" not in declared:
        sections.append('[land]\nadapter = "none"\n')
    sections.extend(_catalog_sections(discovery, checks))
    prefix = existing or ""
    if prefix:
        prefix += "\n" if prefix.endswith("\n") else "\n\n"
    text = prefix + "\n".join(sections)
    _require_loadable(text)
    return text


def has_catalog(existing: str) -> bool:
    return _is_catalog(_declared(existing))


def _is_catalog(declared: Mapping[str, object]) -> bool:
    return "checks" in declared or "levels" in declared


def _is_table(value: object) -> TypeGuard[Mapping[str, object]]:
    return isinstance(value, dict)


def _declared(text: str) -> Mapping[str, object]:
    if sys.version_info >= (3, 11):
        import tomllib
    else:
        import tomli as tomllib
    try:
        data: object = tomllib.loads(text)
    except ValueError as error:
        raise ProfileError(f"invalid TOML in {CONFIG_PATH}: {error}") from error
    return data if _is_table(data) else {}


def _string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _array(values: Sequence[str]) -> str:
    return f"[{', '.join(_string(value) for value in values)}]"


def _runner_section(discovery: Discovery) -> str:
    for profile in discovery.profiles:
        if profile.detection.unit_runner is not None:
            return f"[verify.unit]\nrunner = {_array(profile.detection.unit_runner)}\n"
    return (
        "[verify.unit]\n"
        "# Replace this runner. It reports every acceptance test as not run.\n"
        f"runner = {_array(_PLACEHOLDER_RUNNER)}\n"
    )


def _unique(stem: str, directory: str, taken: set[str]) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", directory).strip("-")
    base = f"{stem}-{slug}" if slug else stem
    candidate, number = base, 2
    while candidate in taken:
        candidate, number = f"{base}-{number}", number + 1
    taken.add(candidate)
    return candidate


def _catalog_sections(discovery: Discovery, checks: Sequence[ProposedCheck]) -> list[str]:
    taken: set[str] = set()
    entries: list[_Entry] = []
    ids: dict[ProposedCheck, str] = {}
    for check in checks:
        ids[check] = _unique(f"{check.stack}-{check.name}", check.directory, taken)
        entries.append(_Entry(ids[check], check.kind, check.command, check.directory))

    members: dict[FirstLevel, list[str]] = {level: [] for level, _ in LEVEL_BUDGETS}
    for level, _ in LEVEL_BUDGETS:
        members[level].extend(ids[check] for check in checks if check.level == level)
    members["land"] = [ids[c] for level, _ in LEVEL_BUDGETS for c in checks if c.level == level]

    guarded: dict[FirstLevel, list[str]] = {level: [] for level in _EARLY_LEVELS}
    full: list[str] = []
    setups: tuple[Setup, ...] = tuple(s for p in discovery.profiles for s in p.detection.setups)
    for setup in setups:
        users = {
            check.level
            for check in checks
            if check.stack == setup.stack and check.setup_dir == setup.directory
        }
        if not users:
            continue
        full_id = _unique(f"{setup.stack}-install", setup.directory, taken)
        entries.append(_Entry(full_id, "static", setup.full, setup.directory))
        full.append(full_id)
        early = [level for level in _EARLY_LEVELS if level in users]
        if not early:
            continue
        guarded_id = full_id
        if setup.guarded != setup.full:
            guarded_id = _unique(f"{setup.stack}-install-missing", setup.directory, taken)
            entries.append(_Entry(guarded_id, "static", setup.guarded, setup.directory))
        # A blocking check outside phase-verify and land draws a catalog warning.
        for level in _EARLY_LEVELS:
            if level in early or level == "phase-verify":
                guarded[level].append(guarded_id)
    for level in _EARLY_LEVELS:
        members[level][:0] = guarded[level]
    members["land"][:0] = full

    sections = [_check_section(entry) for entry in entries]
    sections.extend(
        f"[levels.{level}]\ntrigger = {_string(level)}\nbudget = {budget}\n"
        f"checks = {_array(members[level])}\n"
        for level, budget in LEVEL_BUDGETS
    )
    return sections


def _check_section(entry: _Entry) -> str:
    cwd = f"cwd = {_string(entry.directory)}\n" if entry.directory else ""
    return (
        f"[checks.{entry.check_id}]\nkind = {_string(entry.kind)}\n"
        f"{cwd}command = {_string(entry.command)}\n"
    )


def _require_loadable(text: str) -> None:
    with tempfile.TemporaryDirectory() as directory:
        Path(directory, CONFIG_PATH).write_text(text, encoding="utf-8")
        try:
            load_project_config(directory)
        except ProjectConfigError as error:
            raise ProfileError(f"the proposed {CONFIG_PATH} does not load: {error}") from error

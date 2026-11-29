"""Check that each `orchestra` command declares the record types it writes."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import pytest

from interfaces.interfaces_support import build_landing_world, build_world, invoke
from interfaces.test_cli_exit_codes import GROUPS, Case, format_text, prepare
from orchestra.canon.project import open_store
from orchestra.cli import _build_parser
from orchestra.conductor.briefs.command_writes import COMMAND_WRITES

Snapshot = dict[str, tuple[str, str]]


def _cases() -> list[Case]:
    return [case for cases in GROUPS.values() for case in cases if case.tool == "orchestra"]


def _snapshot(root: Path) -> Snapshot:
    if not (root / ".git").exists():
        return {}
    return {
        record["id"]: (record["record_type"], record["revision"])
        for record in open_store(root).records()
    }


def _written_types(before: Snapshot, after: Snapshot) -> set[str]:
    return {
        kind
        for record_id, (kind, revision) in after.items()
        if before.get(record_id) != (kind, revision)
    }


def _command_path(argv: tuple[str, ...]) -> str:
    args, _ = _build_parser().parse_known_args(list(argv))
    return " ".join(args.command_path)


def _run(case: Case, root: Path, monkeypatch: pytest.MonkeyPatch) -> set[str]:
    prepare(case, root, monkeypatch)
    before = _snapshot(root)
    invoke(
        case.tool,
        [format_text(part, root) for part in case.argv],
        root,
        format_text(case.stdin, root),
    )
    return _written_types(before, _snapshot(root))


class Worlds:
    def __init__(self, factory: pytest.TempPathFactory) -> None:
        self._factory = factory
        self._shared: Path | None = None

    def root(self, world: str) -> Path:
        if world == "bare":
            return self._factory.mktemp("bare")
        if world == "shared":
            if self._shared is None:
                self._shared = build_world(self._factory.mktemp("shared"))
            return self._shared
        if world == "landing":
            return build_landing_world(self._factory.mktemp(world))
        return build_world(self._factory.mktemp(world), wave_started=world == "wave")


def _observe(cases: list[Case], factory: pytest.TempPathFactory) -> dict[str, set[str]]:
    worlds = Worlds(factory)
    observed: dict[str, set[str]] = {}
    for case in cases:
        with pytest.MonkeyPatch.context() as patch:
            written = _run(case, worlds.root(case.world), patch)
        if written:
            observed.setdefault(_command_path(case.argv), set()).update(written)
    return observed


def _problems(
    declared: Mapping[str, tuple[str, ...]], observed: Mapping[str, set[str]]
) -> list[str]:
    problems = [
        f"{path}: writes {kind} but does not declare it"
        for path, kinds in sorted(observed.items())
        for kind in sorted(kinds - set(declared.get(path, ())))
    ]
    problems += [
        f"{path}: declares {kind} but no case writes it"
        for path, kinds in sorted(declared.items())
        for kind in sorted(set(kinds) - observed.get(path, set()))
    ]
    return problems


def test_every_declared_command_matches_its_writes(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    observed = _observe(_cases(), tmp_path_factory)
    assert observed
    assert _problems(COMMAND_WRITES, observed) == []


def test_undeclared_write_fails(tmp_path_factory: pytest.TempPathFactory) -> None:
    case = next(case for case in _cases() if case.name == "task_land_success")
    path = _command_path(case.argv)
    observed = _observe([case], tmp_path_factory)
    assert observed.get(path)
    omitted = sorted(observed[path])[0]
    assert omitted in COMMAND_WRITES.get(path, ()), f"{path} does not declare {omitted}"
    seeded = {path: tuple(kind for kind in COMMAND_WRITES[path] if kind != omitted)}
    assert _problems(seeded, observed) == [f"{path}: writes {omitted} but does not declare it"]

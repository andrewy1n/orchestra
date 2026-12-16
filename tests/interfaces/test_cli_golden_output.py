from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys

import pytest

from orchestra import cli as root_cli
from orchestra.canon import cli as canon_cli
from tests.interfaces.cli_golden_support import (
    TARGETS,
    canon_main,
    capture,
    cases,
    golden_path,
    leaf_paths,
    load_golden,
    orchestra_main,
)

COMPONENT_CLI = re.compile(
    r"^orchestra\.(?:[a-z_]+\.cli(?:\.[a-z_]+)?|cli|views\.status|tools\.command_kit)$"
)
ALLOWLIST = frozenset(
    {
        "orchestra",
        "orchestra.canon",
        "orchestra.canon.errors",
        "orchestra.canon.plugin_groups",
        "orchestra.canon.store_commands",
        "orchestra.canon.types",
        "orchestra.composer",
        "orchestra.conductor",
        "orchestra.conductor.verification",
        "orchestra.conductor.verification.repair_outcomes",
        "orchestra.metrics",
        "orchestra.score",
        "orchestra.sessions",
        "orchestra.stage",
        "orchestra.tools",
        "orchestra.tools.errors",
        "orchestra.tuner",
        "orchestra.tuner.plugins",
        "orchestra.tuner.plugins.evidence_kind",
        "orchestra.views",
    }
)
PROBE = (
    "import importlib, json, sys\n"
    "importlib.import_module(sys.argv[1])\n"
    "print(json.dumps(sorted(name for name in sys.modules"
    " if name == 'orchestra' or name.startswith('orchestra.'))))\n"
)


def _golden_params(target: str) -> list[object]:
    return [pytest.param(name, id=f"{target}:{name}") for name in load_golden(target)]


@pytest.mark.parametrize("name", _golden_params("orchestra"))
def test_orchestra_output_matches_golden(name: str) -> None:
    entry = load_golden("orchestra")[name]
    argv = entry["argv"]
    assert isinstance(argv, list)
    assert capture(orchestra_main, [str(a) for a in argv]) == entry


def test_root_help_groups_recovery_commands_under_plumbing() -> None:
    text = str(capture(orchestra_main, ["--help"])["stdout"])
    before, marker, plumbing = text.partition("\nPlumbing:\n")
    assert marker == "\nPlumbing:\n"
    positions = [plumbing.index(f"    {name} ") for name in ("wave", "task land", "repair")]
    assert positions == sorted(positions)
    descriptions = before.split("positional arguments:\n", 1)[1]
    assert "Start and end the waves of a phase" not in descriptions
    assert "Commit a task worktree, record its evidence" not in descriptions
    assert "Cluster failures into parallel repair lanes" not in descriptions
    assert ",wave," in before
    assert ",repair," in before
    land = str(capture(orchestra_main, ["task", "land", "--help"])["stdout"])
    assert "--evidence" in land
    task = str(capture(orchestra_main, ["task", "--help"])["stdout"])
    assert "resume" in task
    assert "land" in task

    full_parser = root_cli.build_parser()
    full = leaf_paths(full_parser)
    for path in (("wave", "start"), ("task", "land"), ("repair", "start")):
        selected = root_cli.build_parser(list(path))
        assert selected.epilog == full_parser.epilog
        mounted = leaf_paths(selected)
        assert path in mounted
        assert [leaf for leaf in mounted if len(leaf) > 1] == [
            leaf for leaf in full if leaf[0] == path[0]
        ]


@pytest.mark.parametrize("name", _golden_params("canon"))
def test_canon_output_matches_golden(name: str) -> None:
    entry = load_golden("canon")[name]
    argv = entry["argv"]
    assert isinstance(argv, list)
    assert capture(canon_main, [str(a) for a in argv]) == entry


def test_canon_mounts_only_command_after_global_options(monkeypatch: pytest.MonkeyPatch) -> None:
    build_parser = canon_cli.build_parser
    mounted: list[tuple[str, ...]] = []

    def track_parser(*, selected: str | None = None) -> argparse.ArgumentParser:
        parser = build_parser(selected=selected)
        mounted.extend(leaf_paths(parser))
        return parser

    monkeypatch.setattr(canon_cli, "build_parser", track_parser)
    argv = [
        "--root",
        "list",
        "--store=get",
        "--read-only",
        "create",
        "--type",
        "test",
        "--subject",
        "test",
    ]
    result = capture(canon_main, argv)
    assert mounted == [("create",)]
    assert result["exit_code"] == canon_cli.EXIT_ERROR
    assert json.loads(str(result["stdout"]))["error"] == "read_only"


@pytest.mark.parametrize("target", sorted(TARGETS))
def test_golden_files_cover_every_leaf_command(target: str) -> None:
    build, _ = TARGETS[target]
    assert golden_path(target).is_file()
    assert set(load_golden(target)) == set(cases(build()))


def _loaded_modules(module: str) -> list[str]:
    result = subprocess.run(
        [sys.executable, "-c", PROBE, module],
        capture_output=True,
        text=True,
        check=True,
    )
    loaded: list[str] = json.loads(result.stdout)
    return loaded


@pytest.mark.parametrize("module", ["orchestra.cli", "orchestra.canon.cli"])
def test_importing_cli_loads_no_implementation_module(module: str) -> None:
    unexpected = sorted(
        name
        for name in _loaded_modules(module)
        if not COMPONENT_CLI.match(name) and name not in ALLOWLIST
    )
    assert unexpected == []


def test_full_parser_build_loads_no_landing_or_project_module() -> None:
    probe = (
        "import json, sys\n"
        "from orchestra import cli\n"
        "cli.build_parser()\n"
        "print(json.dumps(sorted(name for name in sys.modules"
        " if name.startswith('orchestra.conductor.landing.')"
        " and name != 'orchestra.conductor.landing.repair_limits'"
        " or name == 'orchestra.canon.project')))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True
    )
    assert json.loads(result.stdout) == []


def test_orchestra_root_parser_has_no_options_besides_help() -> None:
    parser = root_cli.build_parser()
    options = {flag for action in parser._actions for flag in action.option_strings}
    assert options == {"-h", "--help"}


def test_orchestra_mounts_only_selected_command() -> None:
    mounted = leaf_paths(root_cli.build_parser(["levels", "run"]))
    assert ("levels", "run") in mounted
    assert ("deliver", "run") not in mounted


@pytest.mark.parametrize("argv", [[], ["--help"], ["-h"], ["no-such-command"]])
def test_orchestra_builds_full_parser_without_known_command(argv: list[str]) -> None:
    assert leaf_paths(root_cli.build_parser(argv)) == leaf_paths(root_cli.build_parser())

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from orchestra.canon.project import open_store
from orchestra.tools.cli_tool import CliTool
from tests.integration.test_land_checks import ALL_PASSING, _git, _world
from tests.integration.walk_support import ORCHESTRA_CMD
from tests.interfaces.interfaces_support import PHASE, PHASE_BODY, TASK, build_world, invoke


def test_view_plan_from_below_the_root(tmp_path: Path) -> None:
    root = build_world(tmp_path)
    nested = root / "nested"
    nested.mkdir()
    expected = invoke("orchestra", ["view", "plan"], root)
    assert expected.code == 0, expected.err
    assert invoke("orchestra", ["view", "plan"], nested) == expected


def _advance_phase(root: Path) -> tuple[Path, str]:
    tree = root / ".worktrees" / PHASE
    (tree / "phase-only.txt").write_text("phase only\n")
    _git(tree, "add", "phase-only.txt")
    _git(tree, "commit", "-qm", "phase change")
    head = _git(tree, "rev-parse", "HEAD")
    assert head != _git(root, "rev-parse", "HEAD")
    return tree, head


def test_verification_uses_phase_head_from_both_folders(tmp_path: Path) -> None:
    root = build_world(tmp_path)
    tree, head = _advance_phase(root)
    args = ["view", "verification", "--phase", PHASE, "--json"]
    from_root = invoke("orchestra", args, root)
    assert from_root.code == 0, from_root.err
    assert invoke("orchestra", args, tree) == from_root
    assert json.loads(from_root.out)["head"] == head


@pytest.mark.parametrize("from_phase_tree", [False, True])
def test_wave_creates_task_at_the_same_place(tmp_path: Path, from_phase_tree: bool) -> None:
    root = build_world(tmp_path)
    tree, head = _advance_phase(root)
    result = invoke(
        "orchestra", ["wave", "start", PHASE, "--json"], tree if from_phase_tree else root
    )
    assert result.code == 0, result.err
    expected = root / ".worktrees" / f"{PHASE}--{TASK}"
    assert open_store(root).resolve("score:work-item", TASK)["payload"]["write_root"] == str(
        expected
    )
    assert _git(expected, "rev-parse", "HEAD") == head


@pytest.mark.parametrize(
    ("landing", "flags", "expected"),
    [
        ("base: stable\n", ("--phase", PHASE), "stable"),
        ("base: stable\n", ("--phase", PHASE, "--base", "main"), "main"),
        ("", ("--phase", PHASE), "main"),
        (None, ("--phase", PHASE), None),
        (None, ("--phase", PHASE, "--base", "main"), "main"),
        ("base: stable\n", (), "main"),
    ],
)
def test_review_brief_uses_the_phase_base(
    tmp_path: Path, landing: str | None, flags: tuple[str, ...], expected: str | None
) -> None:
    root = build_world(tmp_path)
    tree, head = _advance_phase(root)
    _git(root, "branch", "stable", head)
    _set_landing(root, landing)

    result = invoke("orchestra", ["review-brief", *flags], tree)

    if expected is None:
        assert result.code != 0
        assert f"phase {PHASE!r} has no ## Landing section" in result.err
    else:
        assert result.code == 0, result.err
        fork = _git(tree, "merge-base", expected, "HEAD")
        assert f"git diff {fork}..HEAD" in result.out
        assert ("diff --git a/phase-only.txt" in result.out) == (expected == "main")


def _set_landing(root: Path, landing: str | None) -> None:
    project = open_store(root)
    phase = project.resolve("score:phase", PHASE)
    body = (
        PHASE_BODY.replace("base: main\n", landing)
        if landing is not None
        else re.sub(r"## Landing\n.*?(?=## Outcome)", "", PHASE_BODY, flags=re.S)
    )
    project.update(phase["id"], body=body)


@pytest.mark.parametrize("from_phase_tree", [False, True])
@pytest.mark.parametrize(
    ("landing", "override", "expected"),
    [
        ("base: stable\n", None, "stable"),
        ("base: stable\n", "main", "main"),
        ("", None, "main"),
        (None, None, None),
        (None, "main", "main"),
    ],
)
def test_land_uses_the_phase_base(
    tmp_path_factory: pytest.TempPathFactory,
    from_phase_tree: bool,
    landing: str | None,
    override: str | None,
    expected: str | None,
) -> None:
    world = _world(tmp_path_factory, ALL_PASSING)
    _git(world.root, "branch", "stable", "main")
    _set_landing(world.root, landing)
    gh = world.root / "bin" / "gh"
    calls = world.root / "gh-calls"
    world.env["ORCHESTRA_TEST_GH_CALLS"] = str(calls)
    script = gh.read_text()
    gh.write_text(
        script.replace(
            "#!/bin/sh\n", '#!/bin/sh\nprintf "%s\\n" "$*" >> "$ORCHESTRA_TEST_GH_CALLS"\n'
        )
    )
    args = [*ORCHESTRA_CMD, "land", "--phase", PHASE, "--store", str(world.root)]
    if not from_phase_tree:
        args.extend(["--cwd", str(world.tree)])
    if override is not None:
        args.extend(["--base", override])
    result = CliTool(world.tree if from_phase_tree else world.root, env=world.env).capture_group(
        args
    )
    if expected is None:
        assert result.returncode != 0
        assert f"phase {PHASE!r} has no ## Landing section" in result.stderr
        assert not world.remote_branches()
        assert not calls.exists()
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        created = next(
            line for line in calls.read_text().splitlines() if line.startswith("pr create")
        )
        assert f"--base {expected} " in created

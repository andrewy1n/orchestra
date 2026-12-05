from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from canon_support import create
from interfaces.interfaces_support import (
    EFFORT,
    LAND_POLICY,
    PHASE,
    PROOF_PACKET,
    TASK,
    build_world,
)

from orchestra.canon.project import open_store
from tests.integration.walk_support import ORCHESTRA_CMD

BRANCH = f"phase/{PHASE}"

FAKE_GH = """#!/bin/sh
HEAD=$(git rev-parse HEAD)
case "$*" in
  "--version") echo "gh version 2.60.0";;
  "pr list"*) echo '[]';;
  "pr create"*) echo "https://github.com/o/r/pull/7";;
  "pr view https"*) echo '{"number":7,"url":"https://github.com/o/r/pull/7"}';;
  "pr view 7 --json headRefOid") echo "{\\"headRefOid\\":\\"$HEAD\\"}";;
  "pr checks"*) echo '[{"name":"CI","state":"SUCCESS","bucket":"pass"}]';;
  *graphql*) echo "{\\"data\\":{\\"repository\\":{\\"pullRequest\\":{\\"state\\":\\"OPEN\\",\\"headRefOid\\":\\"$HEAD\\",\\"baseRefName\\":\\"main\\",\\"potentialMergeCommit\\":null,\\"baseRef\\":{\\"branchProtectionRule\\":{\\"requiresStatusChecks\\":true,\\"requiredStatusChecks\\":[{\\"context\\":\\"CI\\",\\"app\\":null}]}}}}}}";;
  *check-runs*) echo "[{\\"check_runs\\":[{\\"name\\":\\"CI\\",\\"head_sha\\":\\"$HEAD\\",\\"status\\":\\"completed\\",\\"conclusion\\":\\"success\\",\\"app\\":{\\"id\\":1},\\"html_url\\":\\"https://github.com/o/r/runs/1\\"}]}]";;
  *status*) echo '[{"statuses":[]}]';;
  *rules*) echo '[[]]';;
  *) echo "unexpected gh $*" >&2; exit 1;;
esac
"""


def _catalog(*checks: tuple[str, str]) -> str:
    parts = ['\n[ci]\nworkflow = ".github/workflows/ci.yml"\npython = "3.10"\n']
    for name, command in checks:
        parts.append(f'\n[checks.{name}]\nkind = "static"\ncommand = "{command}"\n')
    names = ", ".join(f'"{name}"' for name, _ in checks)
    parts.append(f'\n[levels.land]\ntrigger = "land"\nbudget = 60\nchecks = [{names}]\n')
    return "".join(parts)


PASSING_AND_FAILING = _catalog(("good-check", "true"), ("bad-check", "false"))
ALL_PASSING = _catalog(("good-check", "true"), ("other-good-check", "true"))
MARKER_NAME = "check-ran.marker"
MARKER_CHECK = _catalog(("marker-check", f"touch {MARKER_NAME}"))
UNKNOWN_CHECK = '\n[levels.land]\ntrigger = "land"\nbudget = 60\nchecks = ["ghost-check"]\n'


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def _seed_landing_world(root: Path, catalog: str) -> None:
    build_world(root)
    project = open_store(root)
    tree = root / ".worktrees" / PHASE
    origin = root.parent / f"{root.name}-origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    _git(root, "remote", "add", "origin", str(origin))
    (tree / "orchestra.toml").write_text(LAND_POLICY + catalog, encoding="utf-8")
    _git(tree, "add", "-A")
    _git(tree, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-qm", "policy")
    head = _git(tree, "rev-parse", "HEAD")
    verify = create(
        project,
        "score:work-item",
        f"verify-{PHASE}",
        {
            "title": "verify",
            "phase": PHASE,
            "kind": "deliver",
            "assignee": "agent",
            "effort": EFFORT,
            "depends_on": [TASK],
            "requirements": ["R1"],
        },
        "## Description\n\nd",
    )
    task = project.resolve("score:work-item", TASK)
    if task["lifecycle_state"] == "planned":
        task = project.update(task["id"], record_type="score:work-item", transition="in_progress")
    if task["lifecycle_state"] != "done":
        project.update(task["id"], record_type="score:work-item", transition="done")
    for state in ("in_progress", "done"):
        verify = project.update(verify["id"], record_type="score:work-item", transition=state)
    acceptance = project.resolve("score:acceptance", TASK)
    for criterion, subject, method, extra in (
        (acceptance["id"], TASK, "check", {"runner": "orchestra"}),
        (f"{PHASE}-review", f"{PHASE}-review", "review", {"evidence_kind": "review"}),
    ):
        create(
            project,
            "tuner:check-run",
            subject,
            {
                "criterion_id": criterion,
                "revision": head,
                "result": "pass",
                "effort": EFFORT,
                "method": method,
                "signed_by": "",
                **extra,
            },
        )
    create(
        project,
        "conductor:proof-packet",
        PHASE,
        {"phase": PHASE, "effort": EFFORT, "revision": head, "base": "main", "kind": "claims"},
        PROOF_PACKET,
    )


class LandWorld:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.tree = root / ".worktrees" / PHASE
        self.origin = root.parent / f"{root.name}-origin.git"
        shim = root / "bin"
        shim.mkdir()
        gh = shim / "gh"
        gh.write_text(FAKE_GH, encoding="utf-8")
        gh.chmod(0o755)
        self.env = dict(os.environ)
        self.env["PATH"] = f"{shim}{os.pathsep}{self.env.get('PATH', '')}"
        self.env["HOME"] = str(root / "home")
        self.env["ORCHESTRA_BASELINE_DIR"] = str(root / "baselines")
        for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_HOST", "CANON_STORE"):
            self.env.pop(name, None)

    def land(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                *ORCHESTRA_CMD,
                "land",
                "--phase",
                PHASE,
                "--cwd",
                str(self.tree),
                "--store",
                str(self.root),
            ],
            cwd=self.tree,
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def remote_branches(self) -> str:
        return _git(self.origin, "branch", "--list")


def _world(factory: pytest.TempPathFactory, catalog: str) -> LandWorld:
    root = factory.mktemp("land")
    _seed_landing_world(root, catalog)
    (root / "home").mkdir()
    return LandWorld(root)


def test_failing_check_stops_before_push(tmp_path_factory: pytest.TempPathFactory) -> None:
    land_world = _world(tmp_path_factory, PASSING_AND_FAILING)

    result = land_world.land()

    assert result.returncode == 1, result.stdout + result.stderr
    assert "bad-check" in result.stdout + result.stderr
    assert BRANCH not in land_world.remote_branches()


def test_passing_checks_push_the_branch(tmp_path_factory: pytest.TempPathFactory) -> None:
    land_world = _world(tmp_path_factory, ALL_PASSING)

    result = land_world.land()

    assert result.returncode == 0, result.stdout + result.stderr
    assert BRANCH in land_world.remote_branches()


def test_level_naming_an_unknown_check_fails_land_before_push(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    land_world = _world(tmp_path_factory, UNKNOWN_CHECK)

    result = land_world.land()

    assert result.returncode != 0, result.stdout + result.stderr
    assert "ghost-check" in result.stdout + result.stderr
    assert BRANCH not in land_world.remote_branches()


def test_dirty_tree_stops_before_any_check(tmp_path_factory: pytest.TempPathFactory) -> None:
    land_world = _world(tmp_path_factory, MARKER_CHECK)
    (land_world.tree / "uncommitted.txt").write_text("dirty\n", encoding="utf-8")

    result = land_world.land()

    assert not (land_world.tree / MARKER_NAME).exists(), result.stdout + result.stderr
    assert result.returncode == 1, result.stdout + result.stderr
    assert BRANCH not in land_world.remote_branches()

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from orchestra import cli
from tests.integration.walk_support import World, build_world

EFFORT = "walk-effort"
MILESTONE = "walk-milestone"
PHASE = "walk-phase"
MET = "The module returns one."
UNMET = "The module is published."
MILESTONE_BODY = f"## Goal\n\nShip the module.\n\n## Exit criteria\n\n- {MET}\n- {UNMET}\n"
PHASE_BODY = """## Problem

The walk phase needs two modules.

## Approach

Add them in order.

## Exit criteria

- Both modules exist.

## Landing

- Branch: `phase/walk-phase`
- Worktree: `.worktrees/walk-phase`
- Base: `main`
"""
BLUEPRINT_BODY = """## Contract

### Requirements

- **R1:** The first module returns one.
- **R2:** The second module returns two.

### Proof intent

- R1: read the module.
- R2: read the module.

### Non-goals

- none

## Implementation Plan

### Touchpoints

- one.py
- two.py

### Local decisions

- none

### Risks and open questions

- none

## Architecture Updates

none
"""
ITEM_BODY = "## Description\n\nWrite {name}.py.\n\n## Approach\n\nOne constant.\n"
ITEMS = (("walk-one", "one", "R1", []), ("walk-two", "two", "R2", ["walk-one"]))
REVIEW_PASS = """\
verdict: PASS
findings: []
integration:
  interfaces: modules
  assumptions: none
  invariants: none
  conflicts:
"""


class Walk:
    def __init__(self, world: World) -> None:
        self.world = world
        self.tree = world.repo / ".worktrees" / PHASE

    def command(self, *argv: str, code: int = 0, cwd: Path | None = None) -> str:
        result = self.world.run(*argv, cwd=cwd)
        assert result.returncode == code, f"{' '.join(argv)}\n{result.stdout}{result.stderr}"
        return result.stdout

    def write(self, name: str, text: str) -> str:
        path = self.world.root / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def record(self, record_type: str, subject: str) -> dict[str, str]:
        listed = json.loads(
            self.command(
                "canon",
                "list",
                "--type",
                record_type,
                "--subject",
                subject,
                "--exact-subject",
                "--full",
            )
        )
        [found] = [r for r in listed["records"] if r["lifecycle_state"] != "superseded"]
        return found


def _seed_as_align_would(walk: Walk) -> None:
    walk.command(
        "canon", "create", "--type", "score:effort", "--subject", EFFORT,
        "--payload", json.dumps({"goal": "Walk", "kind": "deliver"}),
    )  # fmt: skip
    walk.command(
        "canon", "create", "--type", "score:milestone", "--subject", MILESTONE,
        "--payload", json.dumps({"title": "Walk", "ordinal": 1, "effort": EFFORT}),
        "--body-file", walk.write("milestone.md", MILESTONE_BODY),
    )  # fmt: skip
    walk.command(
        "canon", "create", "--type", "score:phase", "--subject", PHASE,
        "--payload", json.dumps(
            {"title": "Walk", "ordinal": 1, "effort": EFFORT, "milestone": MILESTONE}
        ),
        "--body-file", walk.write("phase.md", PHASE_BODY),
    )  # fmt: skip


def _plan(walk: Walk) -> None:
    walk.world.step = "plan"
    phase = walk.record("score:phase", PHASE)
    walk.record("score:milestone", MILESTONE)
    walk.command("canon", "list", "--type", "score:phase", "--where", f"payload.milestone={MILESTONE}", "--full")  # fmt: skip
    walk.command("canon", "list", "--type", "composer:component", "--state", "active", "--full")
    walk.command(
        "canon", "supersede", "--type", "score:phase", "--id", phase["id"],
        "--expected-revision", phase["revision"],
        "--body-file", walk.write("phase.md", PHASE_BODY.replace("in order", "one by one")),
    )  # fmt: skip
    artifact = walk.write("shape.md", "two constants\n")
    published = json.loads(
        walk.command(
            "orchestra",
            "artifact",
            "publish",
            "shape",
            artifact,
            "--effort",
            EFFORT,
            "--phase",
            PHASE,
        )
    )
    pin = published["id"]
    body = walk.write("blueprint.md", BLUEPRINT_BODY)
    digest = walk.command("orchestra", "blueprint-hash", body, "--artifact-id", pin).strip()
    walk.command(
        "canon", "create", "--type", "score:blueprint", "--subject", PHASE,
        "--payload", json.dumps(
            {"phase": PHASE, "effort": EFFORT, "domain": "general", "requirements": ["R1", "R2"],
             "protected_paths": [], "artifact_pins": [pin], "template_version": 1,
             "contract_sha256": digest}
        ),
        "--body-file", body,
    )  # fmt: skip
    for subject, name, requirement, depends_on in ITEMS:
        walk.command(
            "canon", "create", "--type", "score:work-item", "--subject", subject,
            "--payload", json.dumps(
                {"title": name, "assignee": "agent", "effort": EFFORT, "phase": PHASE,
                 "requirements": [requirement], "depends_on": depends_on}
            ),
            "--body", ITEM_BODY.format(name=name),
        )  # fmt: skip
    walk.command("orchestra", "blueprint", "check", "--phase", PHASE)
    assert not walk.tree.exists()


FAKE_CLAUDE = """#!{python}
import json, pathlib, re, sys

prompt = sys.stdin.read()
reply = "done"
if "phase-end reviewer" in prompt:
    reply = {review!r}
elif prompt.startswith("# Write the Outcome"):
    reply = {outcome!r}
else:
    name = re.match(r"# Build task `walk-(\\w+)`", prompt).group(1)
    pathlib.Path(name + ".py").write_text("VALUE = 1\\n")
print(json.dumps({{"type": "result", "is_error": False, "result": reply, "usage": {{}}}}))
"""


def _deliver(walk: Walk) -> None:
    outcome = (
        "## Outcome\n\n### Landed\n\n- both modules\n\n### Deviations\n\n- none\n\n"
        f"### Provides\n\nnone\n\n### Deferred\n\n- none\n\n### Met exit criteria\n\n- {MET}\n"
    )
    claude = walk.world.shim_dir / "claude"
    claude.write_text(
        FAKE_CLAUDE.format(python=sys.executable, review=REVIEW_PASS, outcome=outcome),
        encoding="utf-8",
    )
    claude.chmod(0o755)
    walk.world.step = "deliver"
    walk.command("git", "push", "-q", "origin", "main")
    walk.command("orchestra", "deliver", "start", PHASE)
    while True:
        polled = walk.world.run("orchestra", "deliver", "poll", PHASE, "--wait", "30")
        if polled.returncode != 3:
            break
    assert polled.returncode == 0, polled.stderr
    delivered = json.loads(polled.stdout)
    assert delivered["result"] == "ready"


def test_a_planned_phase_delivers_and_closes_with_skill_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    walk = Walk(build_world(tmp_path))
    shutil.copytree(
        Path(cli.__file__).parent,
        walk.world.repo / "orchestra",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    with (walk.world.repo / ".gitignore").open("a", encoding="utf-8") as handle:
        handle.write("__pycache__/\n")
    walk.world.commit_in(walk.world.repo, "test: include Orchestra package")
    monkeypatch.setenv("ORCHESTRA_STORE", str(walk.world.repo))
    monkeypatch.setenv("CANON_STORE", str(walk.world.repo))
    _seed_as_align_would(walk)

    _plan(walk)

    assert walk.record("score:phase", PHASE)["lifecycle_state"] == "planned"
    branches = walk.world.run("git", "branch", "--list", f"phase/{PHASE}")
    assert branches.stdout.strip() == ""
    assert not walk.tree.exists()

    _deliver(walk)
    walk.world.step = "close"
    closed = json.loads(walk.command("orchestra", "close", "--phase", PHASE))

    walk.world.step = None
    assert closed["ready"] is True
    assert closed["milestone"] == {
        "subject": MILESTONE,
        "goal": "Ship the module.",
        "later_phases": [],
        "exit_criteria": [
            {"criterion": MET, "met": True},
            {"criterion": UNMET, "met": False},
        ],
    }
    blueprints = json.loads(walk.command("canon", "list", "--type", "score:blueprint"))
    assert blueprints["count"] == 1
    assert walk.record("score:phase", PHASE)["lifecycle_state"] == "done"
    assert not walk.tree.exists()

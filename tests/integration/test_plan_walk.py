from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from tests.integration.walk_support import World, build_world

EFFORT = "walk-effort"
MILESTONE = "walk-milestone"
PHASE = "walk-phase"
MET = "The module returns one."
UNMET = "The module is published."
MILESTONE_BODY = f"## Outcome\n\nShip the module.\n\n## Exit criteria\n\n- {MET}\n- {UNMET}\n"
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
ARTIFACT = f".orchestra/artifacts/{PHASE}/shape.md"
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
    walk.command("git", "worktree", "add", "-b", f"phase/{PHASE}", str(walk.tree), "main")
    artifact = walk.tree / ARTIFACT
    artifact.parent.mkdir(parents=True)
    artifact.write_text("two constants\n", encoding="utf-8")
    walk.world.commit_in(walk.tree, "docs: pin the shape")
    body = walk.write("blueprint.md", BLUEPRINT_BODY)
    digest = walk.command(
        "orchestra", "blueprint-hash", body, "--cwd", str(walk.tree), "--artifact", ARTIFACT
    ).strip()
    walk.command(
        "canon", "create", "--type", "score:blueprint", "--subject", PHASE,
        "--payload", json.dumps(
            {"phase": PHASE, "effort": EFFORT, "domain": "general", "requirements": ["R1", "R2"],
             "protected_paths": [], "artifacts": [ARTIFACT], "contract_sha256": digest}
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
    walk.command("orchestra", "blueprint", "check", "--phase", PHASE, "--cwd", str(walk.tree))


def _build(walk: Walk) -> None:
    for subject, name, _requirement, _depends_on in ITEMS:
        started = json.loads(walk.command("orchestra", "wave", "start", PHASE, "--json"))
        [task] = started["tasks"]
        assert task["task"] == subject
        (Path(task["write_root"]) / f"{name}.py").write_text("VALUE = 1\n", encoding="utf-8")
        evidence = {
            "subject": subject,
            "kind": "deliver",
            "result": "pass",
            "verdict": "pass",
            "evidence": f"wrote {name}.py",
        }
        walk.command(
            "orchestra", "task", "land", subject,
            "--evidence", walk.write(f"{subject}.json", json.dumps(evidence)),
        )  # fmt: skip
        walk.command("orchestra", "wave", "end", PHASE)


def _verify(walk: Walk) -> None:
    where = ("--cwd", str(walk.tree))
    started = json.loads(
        walk.command(
            "orchestra",
            "levels",
            "start",
            "--trigger",
            "phase-verify",
            "--phase",
            PHASE,
            *where,
            cwd=walk.tree,
        )
    )
    run = ("--run-id", started["run_id"])
    deadline = time.monotonic() + 60
    while walk.world.run("orchestra", "levels", "poll", *run, *where).returncode == 3:
        assert time.monotonic() < deadline, "levels run did not finish"
        time.sleep(0.1)
    scope = ("--phase", PHASE, "--effort", EFFORT, *where)
    walk.command("orchestra", "levels", "collect", *run, *scope, code=4, cwd=walk.tree)
    head = walk.world.head_of(walk.tree)
    walk.command(
        "orchestra", "review-brief", "--phase", PHASE, "--base", "main", "--phase-head", head,
        cwd=walk.tree,
    )  # fmt: skip
    walk.command(
        "orchestra", "levels", "record", "--check", "review", "--trigger", "phase-verify",
        "--input", walk.write("review.yaml", REVIEW_PASS), *scope,
        cwd=walk.tree,
    )  # fmt: skip
    walk.command("orchestra", "gate", PHASE, *where)


def _deliver(walk: Walk) -> None:
    walk.world.step = "deliver"
    walk.command(
        "canon", "list", "--type", "score:blueprint", "--where", f"payload.phase={PHASE}",
        "--state", "active", "--full",
    )  # fmt: skip
    walk.command("orchestra", "blueprint", "check", "--phase", PHASE, "--cwd", str(walk.tree))
    _build(walk)
    _verify(walk)
    phase = walk.record("score:phase", PHASE)
    outcome = (
        f"{phase['body']}\n\n## Outcome\n\n### Landed\n\n- both modules\n\n"
        f"### Deviations\n\n- none\n\n### Deferred\n\n- none\n\n### Met exit criteria\n\n- {MET}\n"
    )
    walk.command(
        "canon", "supersede", "--type", "score:phase", "--id", phase["id"],
        "--expected-revision", phase["revision"],
        "--body-file", walk.write("outcome.md", outcome),
    )  # fmt: skip
    walk.command("git", "push", "-q", "origin", "main")
    walk.command("orchestra", "land", "--phase", PHASE, "--cwd", str(walk.tree), cwd=walk.tree)


def test_a_planned_phase_delivers_and_closes_with_skill_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    walk = Walk(build_world(tmp_path))
    monkeypatch.setenv("ORCHESTRA_STORE", str(walk.world.repo))
    monkeypatch.setenv("CANON_STORE", str(walk.world.repo))
    _seed_as_align_would(walk)

    _plan(walk)

    assert walk.record("score:phase", PHASE)["lifecycle_state"] == "planned"

    _deliver(walk)
    walk.world.step = "close"
    closed = json.loads(walk.command("orchestra", "close", "--phase", PHASE))

    walk.world.step = None
    assert closed["ready"] is True
    assert closed["milestone"] == {
        "subject": MILESTONE,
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

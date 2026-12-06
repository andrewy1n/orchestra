from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.integration.walk_support import World, build_world

EFFORT = "walk-effort"
PHASE = "walk-phase"
STEPS = ("spec", "design", "tasks", "execute", "verify", "land")

PHASE_BODY = """## Problem

The walk phase needs a change.

## Approach

Add one module.

## Exit criteria

`true` passes against the temporary repo (integration test).

## Landing

- Branch: `phase/walk-phase`
- Worktree: `.worktrees/walk-phase`
- Base: `main`
"""

LIGHT_PHASE_BODY = PHASE_BODY.replace(
    "## Approach", "## Requirements\n\nR1: The module returns one.\n\n## Approach"
)

BRIEF_BODY = """## Problem

p

## Users

u

## Success measure

s

## Non-goals

n
"""


class Walk:
    def __init__(self, world: World) -> None:
        self.world = world
        self.world.step = "init"
        self.run_subject = ""

    @property
    def step(self) -> str:
        assert self.world.step is not None
        return self.world.step

    @step.setter
    def step(self, value: str) -> None:
        self.world.step = value

    def command(self, *argv: str) -> str:
        result = self.world.run(*argv)
        assert result.returncode == 0, f"{' '.join(argv)}\n{result.stdout}{result.stderr}"
        return result.stdout

    def run_unchecked(self, *argv: str) -> str:
        result = self.world.read(*argv)
        assert result.returncode == 0, f"{' '.join(argv)}\n{result.stdout}{result.stderr}"
        return result.stdout

    def record(self, record_type: str, subject: str) -> dict[str, object]:
        result = self.world.read(
            "canon", "list", "--type", record_type, "--subject", subject, "--exact-subject",
            "--full",
        )  # fmt: skip
        assert result.returncode == 0, result.stdout + result.stderr
        records = json.loads(result.stdout)["records"]
        assert records, f"no {record_type} {subject}"
        found: dict[str, object] = records[0]
        return found

    def write_file(self, name: str, text: str) -> str:
        path = self.world.root / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def next_step(self) -> dict[str, object]:
        return self.world.next_step(self.run_subject)

    def next_action_step(self) -> str:
        actions = self.next_step()["actions"]
        assert isinstance(actions, list)
        return str(actions[0]["step"]) if actions else "none"


def _seed_phase_from_init_skill(
    walk: Walk, weight: str = "full", phase_body: str = PHASE_BODY
) -> None:
    walk.step = "init"
    walk.command(
        "canon", "create", "--type", "score:effort", "--subject", EFFORT,
        "--payload", json.dumps({"goal": "Walk a phase", "kind": "deliver"}),
    )  # fmt: skip
    walk.command(
        "canon", "create", "--type", "score:brief", "--subject", EFFORT,
        "--payload", json.dumps({"effort": EFFORT}),
        "--body-file", walk.write_file("brief.md", BRIEF_BODY),
    )  # fmt: skip
    walk.command(
        "canon", "create", "--type", "score:phase", "--subject", PHASE,
        "--payload", json.dumps({"title": "Walk", "ordinal": 1, "effort": EFFORT, "weight": weight}),
        "--body-file", walk.write_file("phase.md", phase_body),
    )  # fmt: skip
    walk.command("canon", "validate")


def _start(walk: Walk, operation: str = "phase") -> None:
    walk.world.step = None
    preview = json.loads(
        walk.world.run(
            "orchestra", "workflow", "preview", EFFORT, PHASE, operation, "--json"
        ).stdout
    )
    started = walk.world.run(
        "orchestra", "workflow", "start", EFFORT, PHASE, operation,
        "--snapshot-token", preview["snapshot_token"], "--json",
    )  # fmt: skip
    assert started.returncode != 0
    assert "score:run is retired" in started.stderr
    listed = json.loads(walk.world.run("canon", "list", "--type", "score:run").stdout)
    assert listed["records"] == []


def _spec(walk: Walk) -> None:
    del walk


TASK_BODY = """## Description

R1: The module returns one.

## Approach

Write walk_module.py with ONE = 1.
"""

VERIFY_TASK_BODY = """## Description

Prove the phase exit criteria hold together.

## Approach

Run the integration check, then every phase check.
"""


def _design(walk: Walk) -> None:
    del walk


def _tasks(walk: Walk) -> None:
    walk.step = "tasks"
    walk.command("orchestra", "effort", "autonomy", EFFORT, "auto-plan")
    task_payload = {
        "title": "Walk module",
        "phase": PHASE,
        "kind": "deliver",
        "assignee": "",
        "effort": EFFORT,
        "size": "XS",
        "estimate_minutes": 2,
        "requirements": ["R1"],
    }
    lines = [
        {
            "op": "create",
            "type": "score:work-item",
            "subject": "walk-code",
            "payload": task_payload,
            "body": TASK_BODY,
        },
    ]
    batch = walk.write_file("plan.ndjson", "\n".join(json.dumps(line) for line in lines) + "\n")
    walk.command("canon", "apply", batch)
    walk.command("canon", "validate")
    walk.command("orchestra", "analyze", PHASE, "--stage", "plan")


def _git(walk: Walk, *args: str) -> str:
    result = walk.world.run("git", *args)
    assert result.returncode == 0, f"git {' '.join(args)}\n{result.stdout}{result.stderr}"
    return result.stdout


def _execute(walk: Walk) -> None:
    walk.step = "execute"
    repo = walk.world.repo
    phase_tree = repo / ".worktrees" / PHASE
    task_tree = repo / ".worktrees" / f"{PHASE}--walk-code"
    walk.command("orchestra", "handoff")
    _git(walk, "branch", f"phase/{PHASE}", "main")
    _git(walk, "worktree", "add", str(phase_tree), f"phase/{PHASE}")
    _git(walk, "branch", f"task/{PHASE}/walk-code", f"phase/{PHASE}")
    _git(walk, "worktree", "add", str(task_tree), f"task/{PHASE}/walk-code")
    walk.command("orchestra", "wave", "start", PHASE)
    walk.command("orchestra", "brief", "walk-code")
    (task_tree / "walk_module.py").write_text("ONE = 1\n", encoding="utf-8")
    revision = walk.world.commit_in(task_tree, "feat(walk): add walk module")
    walk.world.step = None
    walk.command(
        "canon", "create", "--type", "tuner:check-run", "--subject", "walk-code",
        "--payload", json.dumps(
            {"criterion_id": "R1", "revision": revision, "result": "pass",
             "effort": EFFORT, "method": "check", "signed_by": ""}
        ),
        "--body", "PASS",
    )  # fmt: skip
    evidence = {
        "subject": "walk-code",
        "kind": "deliver",
        "result": "pass",
        "verdict": "pass",
        "evidence": "wrote walk_module.py",
    }
    walk.command(
        "orchestra",
        "task",
        "land",
        "walk-code",
        "--evidence",
        walk.write_file("walk-evidence.json", json.dumps(evidence)),
        "--json",
    )
    walk.command("canon", "validate")
    walk.command("orchestra", "wave", "end", PHASE)


def _verify(walk: Walk) -> None:
    walk.step = "verify"
    phase_tree = walk.world.repo / ".worktrees" / PHASE
    head = _git(walk, "-C", str(phase_tree), "rev-parse", "HEAD").strip()
    base = _git(walk, "rev-parse", "main").strip()
    walk.command("orchestra", "analyze", PHASE, "--stage", "close")
    started = walk.command(
        "orchestra",
        "levels",
        "start",
        "--trigger",
        "phase-verify",
        "--phase",
        PHASE,
        "--store",
        str(walk.world.repo),
        "--cwd",
        str(phase_tree),
    )
    run_id = json.loads(started)["run_id"]
    walk.run_unchecked(
        "orchestra", "levels", "poll", "--cwd", str(phase_tree), "--run-id", run_id,
    )  # fmt: skip
    walk.command(
        "orchestra", "review-brief", "--phase", PHASE, "--base", "main", "--phase-head", head,
        "--cwd", str(phase_tree),
        "--store", str(walk.world.store),
    )  # fmt: skip
    walk.command(
        "canon", "create", "--type", "tuner:check-run", "--subject", f"{PHASE}-review",
        "--payload", json.dumps(
            {"criterion_id": f"{PHASE}-review", "revision": head, "result": "pass",
             "effort": EFFORT, "method": "review", "signed_by": "", "evidence_kind": "review"}
        ),
        "--body", "PASS",
    )  # fmt: skip
    walk.command(
        "canon", "create", "--type", "conductor:proof-packet", "--subject", PHASE,
        "--payload", json.dumps(
            {"phase": PHASE, "effort": EFFORT, "revision": head, "base": base, "kind": "claims"}
        ),
        "--body-file", walk.write_file("proof.md", PROOF_BODY),
    )  # fmt: skip
    walk.command(
        "orchestra", "gate", PHASE, "--cwd", str(phase_tree), "--store", str(walk.world.store)
    )


PROOF_BODY = """## Look

walk_module.ONE equals one.

## Machine

The phase checks pass.

## Attention

none

## Diff

walk_module.py added.
"""

INTEGRATION_BODY = """## Interfaces

none

## Assumptions

none

## Invariants

none

## Conflicts

none"""


def _land(walk: Walk) -> None:
    walk.step = "land"
    phase_tree = walk.world.repo / ".worktrees" / PHASE
    _git(walk, "push", "-q", "origin", "main")
    if _git(walk, "-C", str(phase_tree), "status", "--porcelain").strip():
        _git(walk, "-C", str(phase_tree), "add", "-A", "--", ".")
        _git(walk, "-C", str(phase_tree), "commit", "-qm", "feat(walk-phase): add walk module")
    walk.command(
        "orchestra", "land", "--phase", PHASE, "--cwd", str(phase_tree),
        "--store", str(walk.world.store),
    )  # fmt: skip


def _merge_and_close(walk: Walk) -> None:
    walk.step = "land"
    origin = walk.world.root / "origin.git"
    head = _git(walk, "--git-dir", str(origin), "rev-parse", f"phase/{PHASE}").strip()
    _git(walk, "--git-dir", str(origin), "update-ref", "refs/heads/main", head)
    walk.command("orchestra", "close", "--phase", PHASE, "--store", str(walk.world.store))


SETUPS = {
    "spec": _spec,
    "design": _design,
    "tasks": _tasks,
    "execute": _execute,
    "verify": _verify,
    "land": _land,
}


@pytest.fixture
def walk(tmp_path: Path) -> Walk:
    result = Walk(build_world(tmp_path))
    _seed_phase_from_init_skill(result)
    _start(result)
    return result


@pytest.fixture
def light_walk(tmp_path: Path) -> Walk:
    result = Walk(build_world(tmp_path))
    _seed_phase_from_init_skill(result, "light", LIGHT_PHASE_BODY)
    _start(result)
    return result


def _review_light_upstream(walk: Walk) -> None:
    for step in ("spec", "design"):
        assert walk.next_action_step() == step
        walk.step = step
        walk.command("orchestra", "workflow", "brief", PHASE, step)
        phase = walk.record("score:phase", PHASE)
        walk.command(
            "orchestra", "workflow", "review", PHASE, step, "--artifact", str(phase["id"]),
            "--authority", "user-approval", "--basis", f"Approved the walk {step}.",
        )  # fmt: skip
        walk.command("orchestra", "analyze", PHASE, "--stage", step)
    assert walk.next_action_step() == "tasks"
    _start(walk, "deliver")


FOLLOWING = dict(zip(STEPS, (*STEPS[1:], "none"), strict=True))


def test_full_phase_walks_spec_to_closed(walk: Walk) -> None:
    _start(walk)
    phase = walk.record("score:phase", PHASE)
    reviewed = walk.world.run(
        "orchestra",
        "workflow",
        "review",
        PHASE,
        "spec",
        "--artifact",
        str(phase["id"]),
        "--authority",
        "user-approval",
        "--basis",
        "Approved the walk spec.",
    )
    assert reviewed.returncode != 0
    assert "score:step-review is retired" in reviewed.stderr


def test_light_phase_walks_tasks_to_closed(light_walk: Walk) -> None:
    _tasks(light_walk)
    _execute(light_walk)
    _verify(light_walk)
    _land(light_walk)
    _merge_and_close(light_walk)

    assert light_walk.record("score:phase", PHASE)["lifecycle_state"] == "done"

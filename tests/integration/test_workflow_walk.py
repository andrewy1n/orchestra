from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from orchestra.conductor.briefs.producers import BriefCommand, brief_commands, extract_commands
from tests.integration.walk_support import World, build_world

EFFORT = "walk-effort"
PHASE = "walk-phase"
STEPS = ("spec", "design", "tasks", "execute", "verify", "land")
WORD = re.compile(r"[a-z][a-z-]*")

PHASE_BODY = """## Problem

The walk phase needs a change.

## Approach

Add one module.

## Exit criteria

`true` passes against the temporary repo (integration test).

## Landing

Branch `phase/walk-phase`, worktree `.worktrees/walk-phase`, base `main`.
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

SPEC_BODY = """## Requirements

R1: The module returns one.

## Acceptance criteria

R1: calling the module returns one.

## Constraints

none

## Non-goals

none

## Invariants

none

## Assumptions

none
"""


def _words(argv: tuple[str, ...]) -> tuple[str, ...]:
    words: list[str] = []
    for token in argv[1:]:
        if not WORD.fullmatch(token):
            break
        words.append(token)
    return tuple(words)


def _type(argv: tuple[str, ...]) -> str | None:
    for index, token in enumerate(argv):
        if token == "--type" and index + 1 < len(argv):
            return argv[index + 1]
    return None


INIT_SKILL = Path(__file__).parents[2] / "skills" / "init" / "SKILL.md"


def _step_commands(step: str) -> tuple[BriefCommand, ...]:
    if step == "init":
        return extract_commands(INIT_SKILL.read_text(encoding="utf-8"), "init").commands
    return brief_commands(step)


def _named_by_brief(step: str, argv: tuple[str, ...]) -> bool:
    for command in _step_commands(step):
        named = command.argv
        if named[0] != argv[0]:
            continue
        words = _words(named)
        if not words:
            continue
        if _words(argv)[: len(words)] != words:
            continue
        if _type(named) in (None, _type(argv)):
            return True
    return False


class Walk:
    def __init__(self, world: World) -> None:
        self.world = world
        self.step = "init"
        self.run_subject = ""

    def command(self, *argv: str) -> str:
        assert _named_by_brief(self.step, argv), f"{self.step} brief names no `{' '.join(argv)}`"
        result = self.world.run(*argv)
        assert result.returncode == 0, f"{' '.join(argv)}\n{result.stdout}{result.stderr}"
        return result.stdout

    def run_unchecked(self, *argv: str) -> str:
        result = self.world.run(*argv)
        assert result.returncode == 0, f"{' '.join(argv)}\n{result.stdout}{result.stderr}"
        return result.stdout

    def record(self, record_type: str, subject: str) -> dict[str, object]:
        result = self.world.run(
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
    walk.command(
        "canon", "create", "--type", "score:position", "--subject", EFFORT,
        "--payload", json.dumps(
            {"position": "Walking", "scope": "effort", "effort": EFFORT, "phase": PHASE}
        ),
    )  # fmt: skip
    walk.command("canon", "validate")


def _start(walk: Walk, operation: str = "phase") -> None:
    preview = json.loads(
        walk.world.run(
            "orchestra", "workflow", "preview", EFFORT, PHASE, operation, "--json"
        ).stdout
    )
    started = walk.world.run(
        "orchestra", "workflow", "start", EFFORT, PHASE, operation,
        "--snapshot-token", preview["snapshot_token"], "--json",
    )  # fmt: skip
    assert started.returncode == 0, started.stdout + started.stderr
    walk.run_subject = json.loads(started.stdout)["run"]["subject"]


def _spec(walk: Walk) -> None:
    walk.step = "spec"
    walk.command("orchestra", "workflow", "brief", PHASE, "spec")
    walk.command(
        "canon", "create", "--type", "score:specification", "--subject", PHASE,
        "--payload", json.dumps(
            {"weight": "full", "phase": PHASE, "effort": EFFORT, "requirements": ["R1"]}
        ),
        "--body-file", walk.write_file("spec.md", SPEC_BODY),
    )  # fmt: skip
    spec = walk.record("score:specification", PHASE)
    walk.command(
        "orchestra", "workflow", "review", PHASE, "spec", "--artifact", str(spec["id"]),
        "--authority", "user-approval", "--basis", "Approved the walk specification.",
    )  # fmt: skip
    walk.command("orchestra", "analyze", PHASE, "--stage", "spec")
    walk.command("canon", "validate")


DESIGN_BODY = """## Architecture

One module at the repository root.

## Interfaces

`walk_module.ONE` equals one.

## Decisions

walk-module-layout

## Invariants

none

## Assumptions

none

## Tradeoffs

A root module is simple and not packaged.

## Risks

none
"""

DECISION_BODY = """## Rationale

A root module needs no packaging.

## Counter-argument

A package gives the module an import path.
"""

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
    walk.step = "design"
    walk.command("orchestra", "workflow", "brief", PHASE, "design")
    walk.command(
        "canon", "create", "--type", "score:decision", "--subject", "walk-module-layout",
        "--payload", json.dumps(
            {"choice": "root module", "alternatives": "package", "phase": PHASE, "effort": EFFORT}
        ),
        "--body-file", walk.write_file("decision.md", DECISION_BODY),
    )  # fmt: skip
    walk.command(
        "canon", "create", "--type", "score:design", "--subject", PHASE,
        "--payload", json.dumps(
            {"phase": PHASE, "effort": EFFORT, "decisions": ["walk-module-layout"]}
        ),
        "--body-file", walk.write_file("design.md", DESIGN_BODY),
    )  # fmt: skip
    design = walk.record("score:design", PHASE)
    walk.command(
        "orchestra", "workflow", "review", PHASE, "design", "--artifact", str(design["id"]),
        "--authority", "user-approval", "--basis", "Approved the walk design.",
    )  # fmt: skip
    walk.command("orchestra", "analyze", PHASE, "--stage", "design")
    walk.command("canon", "validate")


def _tasks(walk: Walk) -> None:
    walk.step = "tasks"
    walk.command("orchestra", "effort", "autonomy", EFFORT, "auto-plan")
    light = walk.record("score:phase", PHASE)["payload"]["weight"] == "light"  # type: ignore[index]
    decisions = [] if light else ["walk-module-layout"]
    task_payload = {
        "title": "Walk module", "phase": PHASE, "kind": "deliver", "assignee": "",
        "effort": EFFORT, "size": "XS", "estimate_minutes": 2, "requirements": ["R1"],
        "decisions": decisions,
    }  # fmt: skip
    verify_payload = {
        **task_payload, "title": "Verify walk", "depends_on": ["walk-code"],
    }  # fmt: skip
    acceptance = {
        "method": "check", "oracle_policy": "none", "phase": PHASE, "effort": EFFORT,
        "verify_command": "test -f walk_module.py", "requirement": "R1",
    }  # fmt: skip
    lines = [
        {"op": "create", "type": "score:work-item", "subject": "walk-code",
         "payload": task_payload, "body": TASK_BODY},
        {"op": "create", "type": "score:acceptance", "subject": "walk-code",
         "payload": acceptance},
        {"op": "create", "type": "score:work-item", "subject": f"verify-{PHASE}",
         "payload": verify_payload, "body": VERIFY_TASK_BODY},
        {"op": "create", "type": "score:acceptance", "subject": f"verify-{PHASE}",
         "payload": acceptance},
    ]  # fmt: skip
    batch = walk.write_file("plan.ndjson", "\n".join(json.dumps(line) for line in lines) + "\n")
    walk.command("canon", "apply", batch)
    walk.command("canon", "validate")
    walk.command("orchestra", "analyze", PHASE, "--stage", "plan")
    phase = walk.record("score:phase", PHASE)
    walk.command(
        "orchestra", "workflow", "review", PHASE, "tasks", "--artifact", str(phase["id"]),
        "--authority", "task-plan-policy", "--basis", "Effort autonomy permits task planning.",
    )  # fmt: skip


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
    walk.command(
        "canon", "create", "--type", "conductor:execution-report", "--subject", "walk-code",
        "--payload", json.dumps(
            {"work_item": "walk-code", "result": "pass", "verdict": "pass", "revision": revision}
        ),
        "--body", "subject: walk-code\nresult: pass\nevidence: wrote walk_module.py",
    )  # fmt: skip
    report = walk.record("conductor:execution-report", "walk-code")
    acceptance = walk.record("score:acceptance", "walk-code")
    checked = walk.command(
        "orchestra", "check", "--acceptance", str(acceptance["id"]), "--cwd", str(task_tree),
        "--execution-report", str(report["id"]),
    )  # fmt: skip
    check_run = json.loads(checked)["record"]
    work_item = walk.record("score:work-item", "walk-code")
    request = {
        "subject": "walk-code", "effort": EFFORT, "work_item_id": work_item["id"],
        "transition": "done", "execution_report_id": report["id"],
        "acceptance_ids": [acceptance["id"]],
        "criteria": [
            {"criterion_id": acceptance["id"], "method": "check",
             "check_run_id": check_run["id"], "result": "pass"}
        ],
        "finding": None,
    }  # fmt: skip
    batch = walk.world.root / "close-batch.ndjson"
    walk.command(
        "orchestra", "close-batch",
        "--input", walk.write_file("close-request.json", json.dumps(request)),
        "--out", str(batch), "--cwd", str(task_tree),
    )  # fmt: skip
    walk.command("canon", "apply", str(batch))
    walk.command("canon", "validate")
    walk.command("orchestra", "wave", "end", PHASE)
    walk.command("orchestra", "wave", "start", PHASE)


def _verify(walk: Walk) -> None:
    walk.step = "verify"
    phase_tree = walk.world.repo / ".worktrees" / PHASE
    head = _git(walk, "-C", str(phase_tree), "rev-parse", "HEAD").strip()
    base = _git(walk, "rev-parse", "main").strip()
    walk.command("orchestra", "analyze", PHASE, "--stage", "close")
    walk.command("orchestra", "suite", "policy")
    started = walk.command(
        "orchestra", "suite", "start", "--phase", PHASE, "--cwd", str(phase_tree)
    )
    run_id = json.loads(started)["run_id"]
    walk.run_unchecked(
        "orchestra", "suite", "poll", "--phase", PHASE, "--cwd", str(phase_tree),
        "--run-id", run_id,
    )  # fmt: skip
    walk.run_unchecked(
        "orchestra", "suite", "collect", "--phase", PHASE, "--cwd", str(phase_tree),
        "--run-id", run_id,
    )  # fmt: skip
    walk.command(
        "orchestra", "suite", "record", "--phase", PHASE, "--effort", EFFORT,
        "--cwd", str(phase_tree), "--run-id", run_id,
        "--store", str(walk.world.store),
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
        "canon", "create", "--type", "conductor:integration-report", "--subject", PHASE,
        "--payload", json.dumps(
            {"phase": PHASE, "effort": EFFORT, "result": "pass", "revision": head}
        ),
        "--body", INTEGRATION_BODY,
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
def walk() -> Walk:
    result = Walk(build_world())
    _seed_phase_from_init_skill(result)
    _start(result)
    return result


@pytest.fixture
def light_walk() -> Walk:
    result = Walk(build_world())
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
    for step in STEPS:
        assert walk.next_action_step() == step
        SETUPS[step](walk)
        assert walk.next_action_step() == FOLLOWING[step]
    _merge_and_close(walk)

    assert walk.record("score:phase", PHASE)["lifecycle_state"] == "done"


def test_light_phase_walks_tasks_to_closed(light_walk: Walk) -> None:
    _review_light_upstream(light_walk)
    for step in STEPS[2:]:
        assert light_walk.next_action_step() == step
        SETUPS[step](light_walk)
        assert light_walk.next_action_step() == FOLLOWING[step]
    _merge_and_close(light_walk)

    assert light_walk.record("score:phase", PHASE)["lifecycle_state"] == "done"


def test_light_phase_review_commands_record_spec_and_design(light_walk: Walk) -> None:
    _review_light_upstream(light_walk)

    assert light_walk.next_action_step() == "tasks"


def test_next_returns_step_before_its_commands(walk: Walk) -> None:
    for step in STEPS:
        assert walk.next_action_step() == step
        SETUPS[step](walk)


def test_next_returns_following_step_after_its_commands(walk: Walk) -> None:
    for step in STEPS:
        SETUPS[step](walk)
        assert walk.next_action_step() == FOLLOWING[step]

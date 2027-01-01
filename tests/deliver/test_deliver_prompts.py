from __future__ import annotations

import json
from pathlib import Path

import pytest
from deliver_run_support import succeeded

from orchestra.conductor.agents import AgentResult
from orchestra.conductor.verification.evidence.evidence import parse_evidence
from orchestra.config.agent_config import RunnerSpec
from orchestra.config.project_config import CheckSpec
from orchestra.stage.deliver import prompts
from orchestra.stage.deliver.evidence import BLOCKER_KINDS, blocker_in, task_evidence
from orchestra.stage.deliver.routing import Pick, RoutedResult

A = prompts.TaskPrompt("a", "# Brief: a\n\nBuild a.", Path("/w/a"))
B = prompts.TaskPrompt("b", "# Brief: b\n\nBuild b.", Path("/w/b"))
EDIT_PROMPTS = (
    prompts.build_prompt(A),
    prompts.batch_prompt((A, B)),
    prompts.fix_prompt(A, ("types failed",)),
    prompts.resolve_prompt(Path("/w/ph"), "b", ("x.py",), (A, B)),
    prompts.repair_prompt("lane-1", "Fix it.", Path("/w/l")),
)


@pytest.mark.parametrize(
    ("prompt", "required"),
    [
        (
            prompts.build_prompt(A),
            ("/w/a", "Build a.", "BLOCKED a:", "Never run `canon`", "orchestra artifact export"),
        ),
        (
            prompts.batch_prompt((A, B)),
            ("/w/a", "/w/b", "Build a.", "Build b.", "orchestra artifact export"),
        ),
        (
            prompts.fix_prompt(A, ("types failed", "ruff failed")),
            ("/w/a", "- types failed", "- ruff failed", "Build a.", "orchestra artifact export"),
        ),
        (
            prompts.fix_prompt(
                A,
                (
                    "task check test-impacted: fail: selected: impacted tests exited 1; "
                    "failed: tests/test_app.py::test_app",
                ),
            ),
            ("failed: tests/test_app.py::test_app", "impacted tests exited 1"),
        ),
        (
            prompts.resolve_prompt(Path("/w/ph"), "b", ("x.py",), (A, B)),
            ("/w/ph", "`x.py`", "Build a.", "Build b.", "Do not run `git add`"),
        ),
        (
            prompts.resolve_prompt(Path("/w/ph"), "stable", ("x.py",), (), from_base=True),
            (
                "Resolve the merge of `stable` into the phase branch",
                "Keep the agreed phase behavior and the changes from `stable`.",
            ),
        ),
        (
            prompts.resolve_prompt(Path("/w/ph"), "release/1.0", ("x.py",), (), from_base=True),
            (
                "Resolve the merge of `release/1.0` into the phase branch",
                "Keep the agreed phase behavior and the changes from `release/1.0`.",
                "BLOCKED release-1.0:",
            ),
        ),
        (
            prompts.repair_prompt("lane-1", "Fix it.", Path("/w/l")),
            ("/w/l", "Fix it.", "orchestra artifact export"),
        ),
        (
            prompts.review_prompt("## The diff"),
            ("phase-end reviewer", "verdict: PASS | NEEDS_WORK", "## The diff"),
        ),
        (
            prompts.outcome_prompt(
                "## Problem\n\np",
                base="main",
                diff_stat="x.py | 1 +",
                exit_criteria="- It lands.",
                blocker="limit reached",
            ),
            (
                "### Met exit criteria",
                "## Problem",
                "- It lands.",
                "x.py | 1 +",
                "limit reached",
                "[plan]",
                "[code]",
                "[env]",
                "[scope]",
                "- confirmed: <entry>",
                "- broken: <entry>",
            ),
        ),
    ],
)
def test_a_prompt_holds_its_required_sections(prompt: str, required: tuple[str, ...]) -> None:
    assert [text for text in required if text not in prompt] == []


@pytest.mark.parametrize("prompt", EDIT_PROMPTS)
def test_an_edit_job_finishes_its_task_and_runs_tests_one_at_a_time(prompt: str) -> None:
    assert "Run only the affected tests" in prompt
    assert "Do not start several test runs at once" in prompt
    assert "minor side effects instead of stopping" in prompt


@pytest.mark.parametrize("prompt", EDIT_PROMPTS)
def test_an_edit_job_still_blocks_on_contract_and_environment_faults(prompt: str) -> None:
    finish = next(line for line in prompt.splitlines() if "minor side effects" in line)
    blocked = next(line for line in prompt.splitlines() if "reply with the line `BLOCKED" in line)

    assert "A conflict with the Locked Contract" in finish
    assert "missing required input, tool, credential or setting, is never minor" in finish
    assert "when only a check or a test cannot run here, finish the change" in finish
    assert [kind for kind in BLOCKER_KINDS if f"`{kind}`" not in finish] == []
    assert prompt.index(finish) < prompt.index(blocked)


def test_a_builder_gets_each_configured_check_command_and_a_repair_job_does_not() -> None:
    checks = (
        CheckSpec("guards", "dynamic", command="pytest tests/guards"),
        CheckSpec("ui", "dynamic", command="npm test", cwd="web"),
    )

    for prompt in (prompts.build_prompt(A, checks), prompts.batch_prompt((A, B), checks)):
        assert "  - `pytest tests/guards`\n  - `npm test` in `web`\n" in prompt
        assert "While you work, run only the test files that you name." in prompt
        assert "The driver runs the affected tests after your job." in prompt
    assert [prompt for prompt in EDIT_PROMPTS if "Before you finish a task" in prompt] == []


def test_the_outcome_shape_comes_from_the_deliver_brief() -> None:
    shape = prompts.outcome_shape()

    assert shape.startswith("## Outcome")
    assert [line for line in shape.splitlines() if line.startswith("### ")] == [
        "### Landed",
        "### Deviations",
        "### Provides",
        "### Deferred",
        "### Met exit criteria",
    ]


def _parsed(tmp_path: Path, subject: str, result: AgentResult) -> object:
    path = tmp_path / "evidence.json"
    pick = Pick(RunnerSpec("fake", "claude-cli"), "light", ("fake",), "preference", (), ())
    routed = RoutedResult(
        result.status,
        result.error_kind,
        result.final_text,
        result.runner,
        tokens_total=result.tokens_total,
        pick=pick,
    )
    path.write_text(json.dumps(task_evidence(subject, "deliver", routed)))
    return parse_evidence(path)


def test_the_evidence_of_a_finished_job_passes_and_carries_its_tokens(tmp_path: Path) -> None:
    assert _parsed(tmp_path, "a", succeeded("ran pytest: 3 passed", tokens=7)) == {
        "subject": "a",
        "kind": "deliver",
        "result": "pass",
        "verdict": "pass",
        "evidence": "ran pytest: 3 passed",
        "runner": "fake",
        "pool": ["fake"],
        "policy": "preference",
        "dropped": [],
        "tier_moves": [],
        "job_duration_s": 0.0,
        "tokens_total": 7,
    }


def test_the_evidence_of_a_blocked_job_asks_for_a_human(tmp_path: Path) -> None:
    text = "I stopped.\nBLOCKED a: R1 and R2 contradict"

    assert _parsed(tmp_path, "a", succeeded(text)) == {
        "subject": "a",
        "kind": "deliver",
        "result": "blocked",
        "verdict": "inconclusive",
        "evidence": text,
        "blocker": "unspecified: R1 and R2 contradict",
        "needs_human": True,
        "runner": "fake",
        "pool": ["fake"],
        "policy": "preference",
        "dropped": [],
        "tier_moves": [],
        "job_duration_s": 0.0,
    }


def test_a_blocker_for_one_task_does_not_block_another() -> None:
    text = "BLOCKED b: cannot"

    assert blocker_in(text, "a") is None
    assert str(blocker_in(text, "b")) == "unspecified: cannot"

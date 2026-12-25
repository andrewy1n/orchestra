from __future__ import annotations

import json
import os
import shutil
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from evals.planner.calls import (
    CallResult,
    Claude,
    DeviationScore,
    _planner_readable_paths,
    deviation_call,
    equivalence_call,
    planner_call,
    planner_prompt,
)
from evals.planner.cases import Case, Deviation, Edit
from evals.planner.fixture import call_fixture
from orchestra.canon.validation import ValidationError
from orchestra.conductor.briefs.render import render_skill_brief
from orchestra.tools import run_subprocess
from orchestra.tools.cli_tool import Attempt
from orchestra.tools.git import Git
from orchestra.tools.sandbox import SandboxError, SandboxPolicy, attempt_sandboxed, probe_sandbox
from orchestra.tools.testing import ScriptedRun

REPO = Path(__file__).resolve().parents[2]
BLUEPRINT = (
    "## Contract\n### Requirements\n- **R1:** Refuse writes.\n  - On violation: Report the failure."
)
ITEM = {"subject": "guard", "title": "Guard", "requirements": ["R1"], "depends_on": [], "body": ""}
PLAN = {"blueprint": BLUEPRINT, "work_items": [ITEM]}
BASE_ARGS = (
    "claude",
    "--print",
    "--model",
    "haiku",
    "--output-format",
    "json",
    "--setting-sources",
    "user",
    "--no-session-persistence",
    "--restricted",
    "--strict-mcp-config",
)


def _require_host_sandbox() -> None:
    probe = probe_sandbox()
    if not probe.available:
        pytest.skip(probe.reason)


ARGS = (*BASE_ARGS, "--tools", "Read,Glob,Grep,Bash")
JUDGE_ARGS = (*BASE_ARGS, "--tools", "")


@pytest.fixture
def case(tmp_path: Path) -> Case:
    records = tmp_path / "records.json"
    records.write_text("[]", encoding="utf-8")
    return Case(
        "replay",
        "original-phase",
        "2025-01-01T00:00:00Z",
        Git(REPO).text("rev-parse", "HEAD").strip(),
        (Deviation("d1", "Writes made", "A"), Deviation("d2", "Read fails", "B")),
        records,
        tmp_path / "blueprint.md",
        {},
    )


def envelope(result: str, *, is_error: bool = False) -> str:
    return json.dumps(
        {
            "result": result,
            "is_error": is_error,
            "usage": {
                "input_tokens": 1,
                "cache_creation_input_tokens": 2,
                "cache_read_input_tokens": 3,
                "output_tokens": 4,
            },
        }
    )


def scripted_reply(response: str, *, judge: bool = False) -> ScriptedRun:
    return ScriptedRun(Claude, {JUDGE_ARGS if judge else ARGS: response}, Claude.min_version)


def test_planner_prompt_uses_current_plan_sections(case: Case) -> None:
    prompt = planner_prompt(REPO, case.phase)
    assert prompt.startswith(render_skill_brief("plan"))
    assert "Phase: original-phase" in prompt
    assert "write nothing" in prompt


def test_planner_prompt_rejects_a_different_selected_renderer(case: Case, tmp_path: Path) -> None:
    selected_repo = tmp_path / "repo"
    renderer = selected_repo / "orchestra/conductor/briefs/render.py"
    renderer.parent.mkdir(parents=True)
    renderer.write_text("# different renderer", encoding="utf-8")
    calls = selected_repo / "evals/planner/calls.py"
    calls.parent.mkdir(parents=True)
    calls.write_bytes((REPO / "evals/planner/calls.py").read_bytes())
    with pytest.raises(ValueError, match="different planner brief renderer"):
        planner_prompt(selected_repo, case.phase)


def test_planner_returns_plan_and_uses_read_only_fixture(case: Case) -> None:
    run = scripted_reply(envelope(json.dumps(PLAN)))
    result = planner_call(case, "haiku", run, source_repo=REPO, sandbox=False)
    assert result == CallResult(PLAN, 10, None)
    assert run.calls.count(ARGS) == 1
    env = run.envs[-1]
    assert env is not None
    assert env["CANON_READONLY"] == "1"
    assert "CANON_STORE" in env


def test_production_planner_call_limits_writes_to_the_temporary_fixture(
    case: Case, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    policies: list[SandboxPolicy] = []
    claude_path = tmp_path / "claude"
    claude_path.write_text("stub\n", encoding="utf-8")
    claude_path.chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join((str(claude_path.parent), os.environ["PATH"])))

    def no_version_check(_: Claude) -> None:
        return None

    def scripted_sandbox(
        argv: Sequence[str],
        policy: SandboxPolicy,
        *,
        cwd: Path,
        input: str | None,
        timeout: float | None,
        env: Mapping[str, str],
    ) -> Attempt:
        assert Path(argv[0]).is_absolute()
        assert Path(argv[0]) == claude_path.resolve()
        assert cwd.is_relative_to(policy.writable_paths[0])
        assert input is not None
        assert timeout == 1800.0
        assert Path(env["CANON_STORE"]).is_relative_to(policy.writable_paths[0])
        policies.append(policy)
        return Attempt(0, envelope(json.dumps(PLAN)))

    monkeypatch.setattr(Claude, "_check_version", no_version_check)
    monkeypatch.setattr("evals.planner.calls.attempt_sandboxed", scripted_sandbox)
    result = planner_call(case, "haiku", run_subprocess, source_repo=REPO)
    assert result.parsed == PLAN
    assert len(policies) == 1
    assert len(policies[0].writable_paths) == 1
    assert REPO not in policies[0].writable_paths
    assert policies[0].readable_paths is not None
    assert REPO not in policies[0].readable_paths


def test_sandboxed_canon_reads_the_fixture_and_cannot_read_the_shared_store(
    case: Case, tmp_path: Path
) -> None:
    _require_host_sandbox()
    claude_path = tmp_path / "claude-stub"
    claude_path.write_text("stub\n", encoding="utf-8")
    forbidden = tmp_path / "newer-records.txt"
    forbidden.write_text("live checkout data\n", encoding="utf-8")
    with call_fixture(REPO, case.base_revision, [], plan_time=case.plan_time) as (tree, env):
        scratch = tree.parent
        canon_path = shutil.which("canon")
        assert canon_path is not None
        readable_paths = _planner_readable_paths(scratch, claude_path.resolve(), source_repo=REPO)
        policy = SandboxPolicy((scratch,), readable_paths=readable_paths)
        listed = attempt_sandboxed(
            [str(Path(canon_path).resolve()), "list", "--format", "json"],
            policy,
            cwd=tree,
            input=None,
            timeout=30,
            env=env,
        )
        blocked = attempt_sandboxed(
            [
                sys.executable,
                "-c",
                f"open({str(forbidden)!r}, 'rb').read(1)",
            ],
            policy,
            cwd=tree,
            input=None,
            timeout=30,
            env=env,
        )

    assert listed.returncode == 0, listed.stderr
    assert json.loads(listed.stdout)["count"] == 0
    assert blocked.returncode != 0
    assert "PermissionError" in blocked.stderr


def test_live_store_inside_runtime_read_tree_prevents_sandbox_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CANON_STORE", "/usr/local/canon-live")

    with pytest.raises(SandboxError, match="contains the live Canon store"):
        _planner_readable_paths(tmp_path, Path(shutil.which("claude") or "/usr/bin/claude"))


def test_external_evaluator_checkout_needs_no_initialized_live_store(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    repo = tmp_path / "external-repo"
    readable = _planner_readable_paths(scratch, Path("/usr/bin/claude"), source_repo=repo)

    assert Path("/usr") in readable


def test_unparsable_nonzero_planner_output_is_incomplete(
    case: Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = scripted_reply("unused")

    def nonzero_reply(self: Claude, args: Sequence[str], input: str | None) -> Attempt:
        return Attempt(1, "not an envelope", "CLI reported an error")

    monkeypatch.setattr(Claude, "attempt", nonzero_reply)
    result = planner_call(case, "haiku", run, source_repo=REPO, sandbox=False)

    assert result.parsed is None
    assert result.incomplete_reason is not None
    assert "unparsable envelope" in result.incomplete_reason


def test_dangling_frozen_record_stops_production_planner_before_model_call(
    tmp_path: Path,
) -> None:
    records = tmp_path / "records.json"
    records.write_text(
        json.dumps(
            [
                {
                    "record_type": "score:phase",
                    "subject": "planner-eval",
                    "payload": {"title": "Planner eval", "ordinal": 1, "effort": "missing"},
                    "body": "## Problem\nPlan it.\n## Approach\nImplement it.\n## Exit criteria\nIt works.\n",
                    "recorded_at": "2024-01-01T00:00:00+00:00",
                }
            ]
        ),
        encoding="utf-8",
    )
    case = Case(
        "dangling",
        "planner-eval",
        "2024-01-01T00:00:00+00:00",
        Git(REPO).text("rev-parse", "HEAD").strip(),
        (Deviation("d1", "A missing effort", "A"),),
        records,
        tmp_path / "blueprint.md",
        {"d1": (Edit("effort", "required effort"),)},
    )
    run = ScriptedRun(Claude, {}, Claude.min_version)

    with pytest.raises(ValidationError, match="missing"):
        planner_call(case, "haiku", run, source_repo=REPO, sandbox=False)

    assert run.calls == []


@pytest.mark.parametrize(
    ("reply", "reason", "tokens"),
    [
        ("not an envelope", "unparsable", 0),
        (envelope("not a plan"), "unparsable", 10),
        (envelope(json.dumps({**PLAN, "blueprint": "## Approach"})), "missing ## Contract", 10),
        (envelope(json.dumps({**PLAN, "work_items": [{}]})), "expected a string", 10),
        (envelope("Claude usage limit reached", is_error=True), "usage_limit", 10),
        ("Claude usage limit reached", "usage_limit", 0),
    ],
)
def test_invalid_planner_call_is_incomplete(
    case: Case, reply: str, reason: str, tokens: int
) -> None:
    result = planner_call(case, "haiku", scripted_reply(reply), source_repo=REPO, sandbox=False)
    assert result.parsed is None
    assert result.tokens == tokens
    assert result.incomplete_reason is not None
    assert reason in result.incomplete_reason


def score_line(deviation: str, verdict: str, quote: str = "Refuse writes.") -> str:
    return json.dumps({"id": deviation, "verdict": verdict, "reason": "Evidence.", "quote": quote})


def test_deviation_judge_returns_one_score_per_deviation(case: Case) -> None:
    text = "\n".join((score_line("d1", "prevented"), score_line("d2", "not_prevented")))
    run = scripted_reply(envelope(text), judge=True)
    result = deviation_call(case, BLUEPRINT, "haiku", run, source_repo=REPO)
    assert result == CallResult(
        {
            "d1": DeviationScore("prevented", 'Evidence. "Refuse writes."'),
            "d2": DeviationScore("not_prevented", 'Evidence. "Refuse writes."'),
        },
        10,
        None,
    )
    assert run.calls.count(JUDGE_ARGS) == 1


def test_deviation_judge_reads_the_prompt_from_the_selected_repository(
    case: Case, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompt_file = tmp_path / "evals" / "planner" / "judge.md"
    prompt_file.parent.mkdir(parents=True)
    prompt_file.write_text("Selected repository judge instructions.", encoding="utf-8")
    prompts: list[str] = []
    attempt = Claude.attempt

    def capture(self: Claude, args: Sequence[str], prompt: str) -> Attempt:
        prompts.append(prompt)
        return attempt(self, args, prompt)

    monkeypatch.setattr(Claude, "attempt", capture)
    run = scripted_reply(envelope(score_line("d1", "prevented")), judge=True)
    deviation_call(case, BLUEPRINT, "haiku", run, source_repo=tmp_path)
    assert prompts and "Selected repository judge instructions." in prompts[0]


@pytest.mark.parametrize(
    "text",
    [
        "unparsable",
        score_line("d1", "prevented"),
        "\n".join((score_line("d1", "prevented"), score_line("d1", "not_prevented"))),
        "\n".join(
            (score_line("d1", "prevented", "Invented evidence"), score_line("d2", "prevented"))
        ),
        "\n".join((score_line("d1", "maybe"), score_line("d2", "prevented"))),
    ],
)
def test_invalid_deviation_judgment_is_incomplete(case: Case, text: str) -> None:
    run = scripted_reply(envelope(text), judge=True)
    result = deviation_call(case, BLUEPRINT, "haiku", run, source_repo=REPO)
    assert result.parsed is None
    assert result.tokens == 10
    assert result.incomplete_reason is not None


@pytest.mark.parametrize("verdict", ["equivalent", "different", "probably equivalent"])
def test_equivalence_judge(verdict: str, monkeypatch: pytest.MonkeyPatch) -> None:
    prompts: list[str] = []
    attempt = Claude.attempt

    def record(self: Claude, args: list[str], prompt: str) -> Attempt:
        prompts.append(prompt)
        return attempt(self, args, prompt)

    monkeypatch.setattr(Claude, "attempt", record)
    run = scripted_reply(envelope(verdict), judge=True)
    result = equivalence_call(
        BLUEPRINT + "\n### Proof intent\n- R2: Excluded detail",
        BLUEPRINT.replace("### Requirements\n", "").replace(
            "Report the failure.", "Stop immediately."
        ),
        "haiku",
        run,
        source_repo=REPO,
    )
    assert run.calls.count(JUDGE_ARGS) == 1
    (prompt,) = prompts
    assert "Report the failure." in prompt and "Stop immediately." in prompt
    assert "Excluded detail" not in prompt
    if verdict == "probably equivalent":
        assert result.parsed is None
        assert result.incomplete_reason is not None
    else:
        assert result == CallResult(verdict, 10, None)


def test_equivalence_requires_recognized_requirements() -> None:
    run = scripted_reply(envelope("equivalent"), judge=True)
    prose_contract = "## Contract\nThe planner should make a good plan.\n"

    result = equivalence_call(prose_contract, BLUEPRINT, "haiku", run, source_repo=REPO)

    assert result.parsed is None
    assert result.incomplete_reason == "a blueprint has no recognizable requirements"
    assert run.calls.count(JUDGE_ARGS) == 0

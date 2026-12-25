from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from evals.planner.__main__ import main
from evals.planner.calibrate_cmd import case_set_hash
from evals.planner.calls import Claude
from evals.planner.cases import load_case_set
from evals.planner.run_cmd import PLANNER_SOURCES
from orchestra.tools.cli_tool import Attempt
from orchestra.tools.git import Git
from orchestra.tools.testing import ScriptedRun

REPO = Path(__file__).resolve().parents[2]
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
ARGS = (*BASE_ARGS, "--tools", "Read,Glob,Grep,Bash")
JUDGE_ARGS = (*BASE_ARGS, "--tools", "")
ORIGINAL = "## Contract\n### Requirements\n- **R1:** Refuse writes.\n"
SAFEGUARD = "SAFEGUARD"
EDITS = [{"old": "Refuse writes.", "new": f"Refuse writes. {SAFEGUARD}"}]
PLAN = {"blueprint": f"{ORIGINAL}{SAFEGUARD}\n", "work_items": []}


def envelope(result: str, *, is_error: bool = False) -> str:
    return json.dumps({"result": result, "is_error": is_error, "usage": {"input_tokens": 10}})


@dataclass
class Eval:
    repo: Path
    cases: Path
    campaign: Path
    plan_reply: str = field(default_factory=lambda: envelope(json.dumps(PLAN)))
    agreeable_judge: bool = False
    prompts: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)

    def judge_reply(self, prompt: str) -> str:
        mode = prompt.rsplit("\n\nMode: ", 1)[1].split("\n", 1)[0]
        if mode == "equivalence":
            return "equivalent"
        data = json.loads(prompt.rsplit("Input JSON:\n", 1)[1])
        prevented = self.agreeable_judge or SAFEGUARD in data["blueprint"]
        return "\n".join(
            json.dumps(
                {
                    "id": deviation["id"],
                    "verdict": "prevented" if prevented else "not_prevented",
                    "reason": "Evidence.",
                    "quote": "Refuse writes.",
                }
            )
            for deviation in data["deviations"]
        )

    def invoke(self, verb: str, confirm: Callable[[str], bool] | None = None) -> int:
        run = ScriptedRun(
            Claude,
            {ARGS: self.plan_reply, JUDGE_ARGS: envelope("unused")},
            Claude.min_version,
        )

        def ask(question: str) -> bool:
            self.questions.append(question)
            return True if confirm is None else confirm(question)

        argv = [verb, "--campaign-dir", str(self.campaign), "--model", "haiku"]
        argv += ["--cases", str(self.cases), "--repo", str(self.repo)]
        return main(argv, run=run, confirm=ask, sandbox=False)

    def report(self) -> int:
        run = ScriptedRun(Claude, {}, Claude.min_version)
        return main(["report", str(self.campaign)], run=run, confirm=lambda _: False)

    def commit(self, path: str) -> None:
        target = self.repo / path
        target.write_text(target.read_text() + "\nchanged\n")
        git = Git(self.repo)
        git.text("add", "-A")
        git.text("commit", "--quiet", "-m", "change")


@pytest.fixture
def planner_eval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Eval:
    repo = tmp_path / "repo"
    for name in (*PLANNER_SOURCES, "evals/planner/judge.md"):
        source, target = REPO / name, repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copy(source, target)
    git = Git(repo)
    git.text("init", "--quiet")
    git.text("config", "user.name", "Test")
    git.text("config", "user.email", "test@example.com")
    git.text("add", "-A")
    git.text("commit", "--quiet", "-m", "init")

    case = tmp_path / "cases" / "replay"
    case.mkdir(parents=True)
    metadata = {
        "phase": "sample",
        "plan_time": "2025-01-01T00:00:00Z",
        "base_revision": git.text("rev-parse", "HEAD"),
        "deviations": [
            {"id": "d1", "text": "Writes made", "cause": "A"},
            {"id": "d2", "text": "Read fails", "cause": "B"},
        ],
    }
    (case / "case.json").write_text(json.dumps(metadata))
    (case / "records.json").write_text("[]")
    (case / "blueprint.md").write_text(ORIGINAL)
    (case / "calibration.json").write_text(json.dumps({"d1": EDITS, "d2": EDITS}))
    state = Eval(repo, case.parent, tmp_path / "campaign")

    attempt = Claude.attempt

    def scripted_by_prompt(self: Claude, args: list[str], prompt: str) -> Attempt:
        done = attempt(self, args, prompt)
        state.prompts.append(prompt)
        if "--tools" not in args or args[args.index("--tools") + 1] != "":
            return done
        return Attempt(done.returncode, envelope(state.judge_reply(prompt)), done.stderr)

    monkeypatch.setattr(Claude, "attempt", scripted_by_prompt)
    return state


def test_calibrate_then_run_then_report(
    planner_eval: Eval, capsys: pytest.CaptureFixture[str]
) -> None:
    assert planner_eval.invoke("calibrate") == 0
    assert "agreement: 1.000 (4/4)" in capsys.readouterr().out
    saved = json.loads((planner_eval.campaign / "calibration.json").read_text())
    assert saved["model"] == "haiku"
    assert saved["agreement"] == 1.0
    assert saved["case_set_hash"] == case_set_hash(load_case_set(planner_eval.cases))
    assert saved["judge_prompt_commit"] == Git(planner_eval.repo).text("rev-parse", "HEAD")
    assert len(planner_eval.prompts) == 3

    planner_eval.prompts.clear()
    planner_eval.questions.clear()
    assert planner_eval.invoke("run") == 0
    assert len(planner_eval.prompts) == 5
    first, projection = planner_eval.questions
    assert "up to 5 model calls" in first
    assert "projected total is 50 tokens" in projection

    capsys.readouterr()
    assert planner_eval.report() == 0
    assert capsys.readouterr().out == (
        "replay: prevented 4/4 (100%), equivalence equivalent, incomplete 0\n"
        "total: prevented 4/4 (100%), equivalent 1/1 (100%), incomplete 0\n"
    )


def test_calibration_saves_unparsable_judgments_as_incomplete(
    planner_eval: Eval, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(planner_eval, "judge_reply", lambda _: "not a judgment")
    assert planner_eval.invoke("calibrate") == 1
    assert "judge calls are incomplete" in capsys.readouterr().err
    saved = list((planner_eval.campaign / "calibration").rglob("*.json"))
    assert len(saved) == 3
    assert all(
        json.loads(path.read_text())["incomplete_reason"].startswith("unparsable") for path in saved
    )
    assert all(json.loads(path.read_text())["result"] is None for path in saved)
    planner_eval.questions.clear()
    assert planner_eval.invoke("calibrate", lambda _: False) == 1
    assert "up to 3 model calls" in planner_eval.questions[0]
    assert all(path.is_file() for path in saved)
    original = {path: path.read_bytes() for path in saved}
    planner_eval.questions.clear()
    monkeypatch.setattr(planner_eval, "judge_reply", Eval.judge_reply.__get__(planner_eval, Eval))
    planner_eval.prompts.clear()
    assert planner_eval.invoke("calibrate") == 0
    assert len(planner_eval.prompts) == 3
    assert json.loads((planner_eval.campaign / "calibration.json").read_text())["agreement"] == 1.0
    for path in saved:
        attempts = json.loads(path.read_text())["attempts"]
        assert len(attempts) == 2
        assert attempts[0]["result"] is None
        assert attempts[1]["result"] is not None
    assert all(path.read_bytes() != original[path] for path in saved)


def test_run_is_refused_without_calibration(
    planner_eval: Eval, capsys: pytest.CaptureFixture[str]
) -> None:
    assert planner_eval.invoke("run") == 1
    assert "no calibration" in capsys.readouterr().err
    assert planner_eval.prompts == []


def test_run_is_refused_on_low_agreement(
    planner_eval: Eval, capsys: pytest.CaptureFixture[str]
) -> None:
    planner_eval.agreeable_judge = True
    assert planner_eval.invoke("calibrate") == 0
    planner_eval.prompts.clear()
    assert planner_eval.invoke("run") == 1
    assert "agreement 0.5 is below 0.9" in capsys.readouterr().err
    assert planner_eval.prompts == []


@pytest.mark.parametrize(
    ("path", "key"),
    [
        ("orchestra/conductor/briefs/sections/plan.md", "planner_prompt_commit"),
        ("orchestra/score/planning/templates.py", "planner_prompt_commit"),
        ("evals/planner/calls.py", "planner_prompt_commit"),
        ("skills/plan/SKILL.md", "planner_prompt_commit"),
        ("evals/planner/judge.md", "judge_prompt_commit"),
    ],
)
def test_resume_is_refused_after_a_prompt_commit(
    planner_eval: Eval, capsys: pytest.CaptureFixture[str], path: str, key: str
) -> None:
    assert planner_eval.invoke("calibrate") == 0
    assert planner_eval.invoke("run") == 0
    planner_eval.commit(path)
    planner_eval.prompts.clear()
    assert planner_eval.invoke("run") == 1
    assert f"campaign {key} differs" in capsys.readouterr().err
    assert planner_eval.prompts == []


def test_calibration_for_an_old_judge_prompt_is_refused(
    planner_eval: Eval, capsys: pytest.CaptureFixture[str]
) -> None:
    assert planner_eval.invoke("calibrate") == 0
    planner_eval.commit("evals/planner/judge.md")
    assert planner_eval.invoke("run") == 1
    assert "no calibration" in capsys.readouterr().err


def test_run_is_refused_when_case_set_changed_after_calibration(
    planner_eval: Eval, capsys: pytest.CaptureFixture[str]
) -> None:
    assert planner_eval.invoke("calibrate") == 0
    calibration = planner_eval.cases / "replay" / "calibration.json"
    calibration.write_text(
        json.dumps({"d1": [{**EDITS[0], "new": "Changed safeguard."}], "d2": EDITS})
    )
    planner_eval.prompts.clear()

    assert planner_eval.invoke("run") == 1

    assert "no calibration" in capsys.readouterr().err
    assert planner_eval.prompts == []


def test_resume_skips_saved_calls(planner_eval: Eval) -> None:
    assert planner_eval.invoke("calibrate") == 0
    planner_eval.prompts.clear()
    assert planner_eval.invoke("run", lambda question: "projected" not in question) == 1
    assert len(planner_eval.prompts) == 3
    assert planner_eval.invoke("run") == 0
    assert len(planner_eval.prompts) == 5


def test_resume_projects_after_third_call_across_restart(planner_eval: Eval) -> None:
    assert planner_eval.invoke("calibrate") == 0
    folder = planner_eval.campaign / "calls" / "replay"
    folder.mkdir(parents=True)
    for number in (1, 2):
        (folder / f"plan-{number}.json").write_text(
            json.dumps({"result": PLAN, "tokens": 10, "incomplete_reason": None})
        )
    planner_eval.prompts.clear()
    planner_eval.questions.clear()

    assert planner_eval.invoke("run") == 0

    assert len(planner_eval.prompts) == 3
    assert "up to 3 model calls" in planner_eval.questions[0]
    assert "After 3 calls the projected total is 50 tokens" in planner_eval.questions[1]
    assert planner_eval.invoke("run") == 0
    assert len(planner_eval.prompts) == 3


def test_usage_limit_stops_and_saves_nothing(
    planner_eval: Eval, capsys: pytest.CaptureFixture[str]
) -> None:
    assert planner_eval.invoke("calibrate") == 0
    planner_eval.prompts.clear()
    planner_eval.plan_reply = envelope("Claude usage limit reached", is_error=True)
    assert planner_eval.invoke("run") == 1
    assert "usage limit" in capsys.readouterr().err
    assert len(planner_eval.prompts) == 1
    assert not list((planner_eval.campaign / "calls").rglob("*.json"))


def test_resume_counts_possible_calls_after_incomplete_plans(
    planner_eval: Eval, capsys: pytest.CaptureFixture[str]
) -> None:
    assert planner_eval.invoke("calibrate") == 0
    planner_eval.prompts.clear()
    planner_eval.plan_reply = envelope("not a plan")
    assert planner_eval.invoke("run") == 0
    assert len(planner_eval.prompts) == 2
    planner_eval.prompts.clear()
    planner_eval.questions.clear()
    planner_eval.plan_reply = envelope(json.dumps(PLAN))
    assert planner_eval.invoke("run") == 0
    assert planner_eval.questions == []
    assert planner_eval.prompts == []
    assert planner_eval.report() == 0
    assert "incomplete 2" in capsys.readouterr().out
    capsys.readouterr()


def test_all_incomplete_case_reports_na(
    planner_eval: Eval, capsys: pytest.CaptureFixture[str]
) -> None:
    assert planner_eval.invoke("calibrate") == 0
    planner_eval.prompts.clear()
    planner_eval.plan_reply = envelope("not a plan")
    assert planner_eval.invoke("run") == 0
    assert len(planner_eval.prompts) == 2
    capsys.readouterr()
    assert planner_eval.report() == 0
    assert capsys.readouterr().out == (
        "replay: prevented n/a, equivalence n/a, incomplete 2\n"
        "total: prevented n/a, equivalent n/a, incomplete 2\n"
    )


def test_incomplete_equivalence_counts_toward_report(
    planner_eval: Eval, capsys: pytest.CaptureFixture[str]
) -> None:
    assert planner_eval.invoke("calibrate") == 0
    assert planner_eval.invoke("run") == 0
    equivalence = planner_eval.campaign / "calls" / "replay" / "equivalence.json"
    saved = json.loads(equivalence.read_text())
    saved["result"] = None
    equivalence.write_text(json.dumps(saved))
    capsys.readouterr()
    assert planner_eval.report() == 0
    assert capsys.readouterr().out == (
        "replay: prevented 4/4 (100%), equivalence n/a, incomplete 1\n"
        "total: prevented 4/4 (100%), equivalent n/a, incomplete 1\n"
    )

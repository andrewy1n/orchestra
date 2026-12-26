from __future__ import annotations

import io
import json
import sqlite3
import struct
import zlib
from collections.abc import Mapping
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from canon_support import create
from deliver_run_support import Call, FakeClock, FakeRunner, failed
from deliver_support import BLUEPRINT_BODY, PHASE, add_item, git, make_world

from orchestra import cli
from orchestra.canon.content import content_digest
from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.canon.types import JsonObject
from orchestra.conductor.agents import AgentResult
from orchestra.conductor.agents.ledger import Ledger, ledger_path
from orchestra.conductor.agents.telemetry import read_run_state
from orchestra.conductor.phases.progress.blueprint_check import blueprint_problems
from orchestra.score.planning.artifact_records import publish
from orchestra.score.planning.artifacts import ArtifactError, compute_blueprint_contract_sha256
from orchestra.score.planning.blueprint import compute_contract_sha256, current_blueprint_record
from orchestra.stage import plan_review
from orchestra.stage.deliver import preflight
from orchestra.stage.deliver.routing import NO_FLAGS, RunnerFlags

_AGENTS = (
    '\n[agents]\ntier_order = ["light", "heavy"]\nquota_wait_max_s = 0\n'
    '[agents.runners.one]\nadapter = "claude-cli"\nmodel = "one"\n'
    '[agents.runners.two]\nadapter = "claude-cli"\nmodel = "two"\n'
    '[agents.tiers.light]\npool = ["one", "two"]\npolicy = "preference"\n'
    '[agents.tiers.heavy]\npool = ["two"]\npolicy = "preference"\n'
    '[agents.sizes]\nXS = "light"\nS = "light"\nM = "light"\nL = "heavy"\nXL = "heavy"\n'
    '[agents.roles]\nrepair = "light"\nreview = "light"\n'
)
_GAP = {"cause": "A", "gap": "g", "evidence": "e", "fix": "f"}
_PASS = json.dumps({"verdict": "PASS", "gaps": []})
_NEEDS_WORK = json.dumps({"verdict": "NEEDS_WORK", "gaps": [_GAP]})


def _world(tmp_path: Path) -> tuple[Project, Path]:
    return make_world(tmp_path, config=_AGENTS)


def _answering(text: str) -> FakeRunner:
    return FakeRunner(lambda call: text)


def _use(monkeypatch: pytest.MonkeyPatch, runner: FakeRunner) -> None:
    monkeypatch.setattr(plan_review, "configured_adapter", lambda spec: runner)


def _run(
    project: Project,
    repo: Path,
    runner: FakeRunner,
    *,
    flags: RunnerFlags = NO_FLAGS,
    clock: FakeClock | None = None,
) -> JsonObject:
    clock = clock or FakeClock()
    return plan_review.review(
        project,
        repo,
        repo,
        PHASE,
        stream=io.StringIO(),
        flags=flags,
        adapter_for=lambda spec: runner,
        clock=clock.time,
        sleep=clock.sleep,
    )


def _command(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    runner: FakeRunner,
    *args: str,
    phase: str = PHASE,
) -> tuple[int, str, str]:
    _use(monkeypatch, runner)
    monkeypatch.chdir(repo)
    capsys.readouterr()
    code = cli.main(["plan", "review", phase, *args])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _review_dir(repo: Path) -> Path:
    return repo / ".git" / "orchestra" / "plan-review" / PHASE


def _tree(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_a_pass_prints_one_object_and_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project, repo = _world(tmp_path)
    runner = _answering(_PASS)

    code, out, _ = _command(monkeypatch, capsys, repo, runner)

    result = json.loads(out)
    blueprint = current_blueprint_record(project.records(), PHASE)
    assert blueprint is not None
    assert code == 0
    assert list(result) == [
        "phase",
        "blueprint",
        "contract_sha256",
        "revision",
        "verdict",
        "gaps",
        "runner",
        "model",
        "tokens_total",
        "report",
    ]
    assert result["phase"] == PHASE
    assert result["blueprint"] == blueprint["id"]
    assert result["contract_sha256"] == blueprint["payload"]["contract_sha256"]
    assert result["revision"] == git(repo, "rev-parse", "HEAD")
    assert (result["verdict"], result["gaps"]) == ("PASS", [])
    assert result["runner"] in {"one", "two"}
    assert result["tokens_total"] == 10
    assert [(call.role, call.cwd) for call in runner.calls] == [("review", repo)]


def test_needs_work_keeps_each_gap_and_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _, repo = _world(tmp_path)
    gaps = [
        {"cause": "B", "gap": "no bound", "evidence": "R1 has no bound", "fix": "add one"},
        {"cause": "E", "gap": "clash", "evidence": "Outcome of p1", "fix": "align"},
    ]
    answer = json.dumps({"verdict": "NEEDS_WORK", "gaps": gaps})

    code, out, _ = _command(monkeypatch, capsys, repo, _answering(answer))

    assert code == 0
    assert json.loads(out)["verdict"] == "NEEDS_WORK"
    assert json.loads(out)["gaps"] == gaps


def test_the_report_is_a_saved_copy_of_the_object_in_the_git_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _, repo = _world(tmp_path)

    _, out, _ = _command(monkeypatch, capsys, repo, _answering(_NEEDS_WORK))

    result = json.loads(out)
    report = Path(result["report"])
    assert report == _review_dir(repo).resolve() / "report.json"
    assert json.loads(report.read_text()) == result


@pytest.mark.parametrize("fence", ["```json\n{}\n```", "Here is the review.\n\n```\n{}\n```\n"])
def test_an_answer_in_a_code_fence_is_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], fence: str
) -> None:
    _, repo = _world(tmp_path)

    code, out, _ = _command(monkeypatch, capsys, repo, _answering(fence.format(_NEEDS_WORK)))

    assert code == 0
    assert json.loads(out)["gaps"] == [_GAP]


@pytest.mark.parametrize(
    ("options", "phase", "missing"),
    [
        ({}, "absent", "phase 'absent' not found"),
        ({"blueprint": False}, PHASE, "has no active score:blueprint"),
        ({"items": {}}, PHASE, "has no work items"),
    ],
)
def test_a_missing_part_is_named_and_starts_no_job(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    options: Mapping[str, object],
    phase: str,
    missing: str,
) -> None:
    project, repo = make_world(tmp_path, config=_AGENTS, **options)  # pyright: ignore[reportArgumentType] -- options holds only make_world keywords
    runner = _answering(_PASS)

    code, out, err = _command(monkeypatch, capsys, repo, runner, phase=phase)

    assert code == 1
    assert out == ""
    assert missing in err
    assert runner.calls == []
    assert not _review_dir(repo).exists()
    assert project.records()


def _text_pin(project: Project, tmp_path: Path) -> str:
    return publish(project, "design-notes", tmp_path / "notes.md", b"# Decided\n\nUse a queue.\n")[
        "id"
    ]


def _png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\x00\x00"))
        + chunk(b"IEND", b"")
    )


def _pinned_world(tmp_path: Path) -> tuple[Project, Path]:
    project, repo = make_world(tmp_path, config=_AGENTS, blueprint=False)
    text_pin = _text_pin(project, tmp_path)
    image_pin = publish(project, "mockup", tmp_path / "mockup.png", _png())["id"]
    contract = body_sections(BLUEPRINT_BODY)["Contract"]
    digest = compute_blueprint_contract_sha256(
        repo, contract, artifact_pins=[text_pin, image_pin], project=project
    )
    create(
        project,
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": "ef",
            "domain": "general",
            "requirements": ["R1"],
            "template_version": 1,
            "artifact_pins": [text_pin, image_pin],
            "contract_sha256": digest,
        },
        BLUEPRINT_BODY,
    )
    return project, repo


def _milestone_world(tmp_path: Path) -> tuple[Project, Path]:
    project, repo = make_world(tmp_path, items={"a": (), "b": ()}, config=_AGENTS)
    create(
        project,
        "score:milestone",
        "m1",
        {"title": "M1", "ordinal": 1, "effort": "ef"},
        "## Goal\n\nShip the queue worker.\n\n## Exit criteria\n\n- It ships.\n",
    )
    phase = next(
        record
        for record in project.records()
        if record["subject"] == PHASE and record["record_type"] == "score:phase"
    )
    project.update(phase["id"], payload={"milestone": "m1", "ordinal": 3})
    for slug, ordinal, state in (("earlier", 1, "done"), ("later", 5, "done"), ("open", 2, None)):
        record = create(
            project,
            "score:phase",
            slug,
            {"title": slug, "ordinal": ordinal, "effort": "ef", "milestone": "m1"},
            f"## Problem\n\np\n\n## Approach\n\na\n\n## Exit criteria\n\n- c\n\n"
            f"## Outcome\n\n### Landed\n\nLanded text of {slug}.\n",
        )
        if state:
            project.update(record["id"], transition="in_progress")
            project.update(record["id"], transition="done")
    return project, repo


def test_the_prompt_holds_the_planning_records(tmp_path: Path) -> None:
    project, repo = _milestone_world(tmp_path)
    runner = _answering(_PASS)

    _run(project, repo, runner)

    (call,) = runner.calls
    prompt = call.prompt
    assert "Do a." in prompt and "Do b." in prompt
    assert "## Problem\n\np" in prompt
    assert "- **R1:** It works." in prompt
    assert "Ship the queue worker." in prompt
    assert "Landed text of earlier." in prompt
    assert "Landed text of later." not in prompt
    assert "Landed text of open." not in prompt
    assert "never run `canon` or `orchestra`" in prompt.lower()
    assert all(f"- `{cause}`:" in prompt for cause in "ABCDE")
    assert "evidence" in prompt
    assert "no remark on style" in prompt.lower()
    assert '"verdict"' in prompt and "NEEDS_WORK" in prompt


def test_the_prompt_holds_each_work_item_with_its_fields(tmp_path: Path) -> None:
    project, repo = _milestone_world(tmp_path)
    runner = _answering(_PASS)

    _run(project, repo, runner)

    prompt = runner.calls[0].prompt
    assert "### a\n" in prompt and "### b\n" in prompt
    assert "- requirements: R1" in prompt
    assert prompt.index("### a\n") < prompt.index("### b\n")


def test_a_phase_without_a_milestone_says_so_in_the_prompt(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    runner = _answering(_PASS)

    _run(project, repo, runner)

    assert "The phase has no milestone." in runner.calls[0].prompt


def test_a_pinned_text_shows_its_text_and_an_image_shows_its_name(tmp_path: Path) -> None:
    project, repo = _pinned_world(tmp_path)
    runner = _answering(_PASS)

    _run(project, repo, runner)

    prompt = runner.calls[0].prompt
    assert "Use a queue." in prompt
    assert "design-notes" in prompt
    assert "mockup" in prompt
    assert "Binary artifact" in prompt
    assert "orchestra artifact export" not in prompt


def test_a_corrupt_pinned_artifact_prints_the_reader_error_and_starts_no_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project, repo = _pinned_world(tmp_path)
    notes = b"# Decided\n\nUse a queue.\n"
    with closing(sqlite3.connect(project.store_path / "canon.db", isolation_level=None)) as db:
        db.execute("DELETE FROM content WHERE digest=?", (content_digest(notes),))
    runner = _answering(_PASS)

    code, out, err = _command(monkeypatch, capsys, repo, runner)

    assert code == 1
    assert out == ""
    assert "artifact revision" in err
    assert runner.calls == []
    assert not _review_dir(repo).exists()
    with pytest.raises(ArtifactError):
        plan_review.gather(project, repo, PHASE)


def test_the_job_is_read_only_and_runs_in_the_checkout(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    seen: list[tuple[str, str, str, bool]] = []

    from orchestra.conductor.agents import AgentJob

    class Spy:
        def run(self, job: AgentJob) -> AgentResult:
            seen.append((job.role, job.tools, str(job.cwd), job.sandbox))
            return AgentResult("ok", "none", _PASS, "spy")

    clock = FakeClock()
    plan_review.review(
        project,
        repo,
        repo,
        PHASE,
        stream=io.StringIO(),
        adapter_for=lambda spec: Spy(),
        clock=clock.time,
        sleep=clock.sleep,
    )

    assert seen == [("review", "read-only", str(repo), True)]


def test_a_runner_fault_moves_the_job_to_the_next_runner(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)

    def behave(call: Call) -> AgentResult | str:
        return failed("fault", "rate_limit") if call.model == "one" else _PASS

    runner = FakeRunner(behave)

    result = _run(project, repo, runner, flags=RunnerFlags(prefer=("one",)))

    assert [call.model for call in runner.calls] == ["one", "two"]
    assert result["runner"] == "two"
    assert result["verdict"] == "PASS"


def test_every_runner_faulting_fails_with_the_reason_and_the_transcript_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _, repo = _world(tmp_path)
    runner = FakeRunner(lambda call: failed("fault", "crash"))

    code, out, err = _command(monkeypatch, capsys, repo, runner)

    assert code == 1
    assert out == ""
    assert "error kind crash" in err
    assert "transcript:" in err
    assert not (_review_dir(repo) / "report.json").exists()


def test_a_failed_review_leaves_no_report_of_an_earlier_review(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    _run(project, repo, _answering(json.dumps({"verdict": "PASS", "gaps": []})))
    report = _review_dir(repo) / "report.json"
    assert report.is_file()

    with pytest.raises(plan_review.ReviewFailed):
        _run(project, repo, _answering("not json"))

    assert not report.exists()


@pytest.mark.parametrize(
    "answer",
    [
        "not json",
        "[]",
        json.dumps({"verdict": "MAYBE", "gaps": []}),
        json.dumps({"verdict": "PASS", "gaps": [_GAP]}),
        json.dumps({"verdict": "NEEDS_WORK", "gaps": []}),
        json.dumps({"verdict": "NEEDS_WORK", "gaps": [{**_GAP, "cause": "F"}]}),
        json.dumps({"verdict": "NEEDS_WORK", "gaps": [{**_GAP, "fix": ""}]}),
        json.dumps({"verdict": "NEEDS_WORK", "gaps": [{"cause": "A", "gap": "g"}]}),
        json.dumps({"verdict": "NEEDS_WORK", "gaps": ["text"]}),
        json.dumps({"verdict": "PASS"}),
    ],
)
def test_an_answer_that_is_not_valid_fails_and_prints_no_gaps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], answer: str
) -> None:
    _, repo = _world(tmp_path)

    code, out, err = _command(monkeypatch, capsys, repo, _answering(answer))

    assert code == 1
    assert out == ""
    assert "the review answer is not valid" in err
    assert "transcript:" in err
    assert ".transcript" in err
    assert not (_review_dir(repo) / "report.json").exists()


def test_no_runner_for_the_flags_fails_before_any_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _, repo = _world(tmp_path)
    runner = _answering(_PASS)

    code, _, err = _command(
        monkeypatch, capsys, repo, runner, "--exclude", "one", "--exclude", "two"
    )

    assert code == 1
    assert "no runner can take the job" in err
    assert "transcript:" in err
    assert runner.calls == []


@pytest.mark.parametrize(
    ("args", "models"),
    [
        (("--prefer", "two"), ["two"]),
        (("--exclude", "one"), ["two"]),
        (("--runner", "two"), ["two"]),
        (("--runner", "one"), ["one"]),
    ],
)
def test_the_runner_flags_pick_the_runner_as_in_deliver(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: tuple[str, ...],
    models: list[str],
) -> None:
    _, repo = _world(tmp_path)
    runner = _answering(_PASS)

    code, _, _ = _command(monkeypatch, capsys, repo, runner, *args)

    assert code == 0
    assert [call.model for call in runner.calls] == models


@pytest.mark.parametrize(
    "args",
    [("--runner", "ghost"), ("--prefer", "ghost"), ("--runner", "one", "--exclude", "two")],
)
def test_a_bad_runner_flag_is_refused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: tuple[str, ...],
) -> None:
    _, repo = _world(tmp_path)
    runner = _answering(_PASS)

    code, _, err = _command(monkeypatch, capsys, repo, runner, *args)

    assert code == 1
    assert "runner" in err
    assert runner.calls == []


def test_a_job_that_changes_the_checkout_fails_the_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _, repo = _world(tmp_path)

    def touch(call: Call) -> str:
        (call.cwd / "stray.txt").write_text("x\n")
        return _PASS

    code, out, err = _command(monkeypatch, capsys, repo, FakeRunner(touch))

    assert code == 1
    assert out == ""
    assert "broke the safety rules" in err
    assert not (_review_dir(repo) / "report.json").exists()


def _delivery_files(repo: Path) -> dict[str, bytes]:
    root = repo / ".git" / "orchestra" / "deliver"
    return {name: data for name, data in _tree(root).items() if name != "runners.jsonl"}


def _store_files(project: Project) -> dict[str, bytes]:
    return {
        name: data
        for name, data in _tree(project.store_path).items()
        if not name.startswith("canon.db-") and not name.endswith((".lock", ".log"))
    }


def test_a_review_leaves_the_store_and_the_delivery_state_as_they_were(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    records = project.records()
    delivery = _delivery_files(repo)
    clock = FakeClock()

    _run(project, repo, _answering(_NEEDS_WORK), clock=clock)

    assert project.records() == records
    assert _delivery_files(repo) == delivery
    assert read_run_state(repo, PHASE) is None
    assert not (repo / ".git" / "orchestra" / "deliver" / PHASE).exists()
    assert (_review_dir(repo) / "run.log").is_file()
    assert (_review_dir(repo) / "report.json").is_file()
    ledger = repo / ".git" / "orchestra" / "deliver" / "runners.jsonl"
    assert ledger.is_file() and ledger.read_text().strip()


def test_a_quota_wait_writes_no_run_state(tmp_path: Path) -> None:
    waiting = _AGENTS.replace("quota_wait_max_s = 0", "quota_wait_max_s = 100\ncooldown_s = 100")
    project, repo = make_world(tmp_path, config=waiting)
    clock = FakeClock()
    ledger = Ledger(ledger_path(repo), clock.time)
    for name in ("one", "two"):
        for _ in range(3):
            ledger.end(ledger.start(name, (name,)), name, "crash")

    result = _run(project, repo, _answering(_PASS), clock=clock)

    assert result["verdict"] == "PASS"
    assert clock.sleeps
    assert read_run_state(repo, PHASE) is None
    assert not (repo / ".git" / "orchestra" / "deliver" / PHASE).exists()
    events = (_review_dir(repo) / "events.jsonl").read_text()
    assert '"kind": "WAIT"' in events


def _check_results(project: Project, repo: Path) -> tuple[tuple[str, ...], tuple[str, str]]:
    ready = preflight.prepare(project, repo, PHASE)
    problems = blueprint_problems(project.records(), PHASE, repo, project=project)
    return problems, (ready.blueprint.contract_sha256, ready.phase.subject)


def test_a_needs_work_review_changes_neither_the_blueprint_check_nor_the_preflight(
    tmp_path: Path,
) -> None:
    project, repo = _world(tmp_path)
    before = _check_results(project, repo)

    result = _run(project, repo, _answering(_NEEDS_WORK))

    assert result["verdict"] == "NEEDS_WORK"
    assert _check_results(project, repo) == before
    assert not before[0]


def test_the_contract_hash_in_the_result_is_the_one_of_the_stored_contract(
    tmp_path: Path,
) -> None:
    project, repo = _world(tmp_path)

    result = _run(project, repo, _answering(_PASS))

    contract = body_sections(BLUEPRINT_BODY)["Contract"]
    assert result["contract_sha256"] == compute_contract_sha256(contract)


def test_an_item_added_after_the_blueprint_is_in_the_prompt(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    add_item(project, "late")
    runner = _answering(_PASS)

    _run(project, repo, runner)

    assert "### late\n" in runner.calls[0].prompt


def test_each_job_gets_a_prompt_file_and_a_log_line_in_its_own_directory(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)

    _run(project, repo, _answering(_PASS))

    names = sorted(path.name for path in _review_dir(repo).iterdir())
    assert "events.jsonl" in names and "jobs.jsonl" in names and "run.log" in names
    assert any(name.endswith(f"review-plan-{PHASE}.md") for name in names)


def test_the_prompt_builder_is_pure(tmp_path: Path) -> None:
    project, repo = _milestone_world(tmp_path)
    inputs = plan_review.gather(project, repo, PHASE)

    first = plan_review.prompt(inputs, "abc")

    assert first == plan_review.prompt(replace(inputs), "abc")
    assert "`abc`" in first

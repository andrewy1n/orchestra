from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from orchestra.canon.check_run import read_check_runs
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.project import Project, open_store
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.landing import gate
from orchestra.conductor.landing.landing import LandingPlace
from orchestra.conductor.verification.evidence.revision import revision_matches
from orchestra.conductor.verification.repair_proof import (
    Covers,
    latest_proof,
    proof_runs,
    proof_status,
    read_proof,
    record_proof,
    reusable_proof,
    runner_problem,
    sign_off_status,
    sign_offs,
    start_problems,
)
from orchestra.conductor.verification.repair_records import open_repair, sign_off
from orchestra.conductor.verification.review.repair_brief import _store_failures
from orchestra.score.planning.phase import current_phase_model
from orchestra.score.planning.repair import Repair, read_repair
from orchestra.tuner.meta.regression_replay import Outcome, Reason, RegressionReplay, RunResult

PHASE_BODY = "## Problem\n\nWrong.\n\n## Approach\n\nFix.\n\n## Exit criteria\n\nRight."
TEST = "tests/test_add.py::test_add"
HEAD = "a" * 40
LATER = "b" * 40
BASE = "c" * 40


@pytest.fixture
def project(store: Path) -> Project:
    project = open_store(store)
    project.create(record_type="score:effort", subject="workflow", payload={"goal": "Work"})
    return project


def _repair(project: Project, slug: str = "wrong-result", **extra: str) -> Repair:
    fields: JsonObject = {
        "effort": "workflow",
        "exception": "No repro",
        "exception_approved_by": "Pat",
        **extra,
    }
    open_repair(
        project,
        slug,
        title=slug,
        source="manual",
        observed="It returns zero.",
        expected="It returns one.",
        fields=fields,
    )
    record = project.find("score:repair", slug)
    assert record is not None
    return read_repair(record)


def _phase(project: Project, repairs: list[str]) -> None:
    project.create(
        record_type="score:phase",
        subject="fix",
        payload={"title": "Fix", "ordinal": 1, "effort": "workflow", "repairs": [*repairs]},
        body=PHASE_BODY,
    )


def _replay(
    reason: Reason | None = None,
    *,
    head: str = HEAD,
    test: str = TEST,
    base: Outcome = "failed",
    on_head: Outcome = "passed",
) -> RegressionReplay:
    return RegressionReplay(
        test,
        BASE,
        head,
        RunResult(base, "base printed\nline two"),
        RunResult(on_head, "head printed"),
        reason,
    )


def _prove(project: Project, replay: RegressionReplay, slug: str = "wrong-result") -> Record:
    return record_proof(
        project, phase="fix", effort="workflow", repair=slug, replay=replay, duration_s=1.5
    )


def _covers(head: str) -> Covers:
    return lambda revision: revision_matches(revision, head)


def test_a_proof_names_the_repair_the_test_both_commits_and_both_outputs(project: Project) -> None:
    _repair(project)
    _phase(project, ["wrong-result"])

    record = _prove(project, _replay())

    run = read_check_runs([record])[0]
    assert (run.repair, run.phase, run.trigger, run.method, run.result) == (
        "wrong-result",
        "fix",
        "phase-verify",
        "check",
        "pass",
    )
    assert run.check is None
    assert record["subject"] == "fix:repair-wrong-result"
    proof = read_proof(run)
    assert (proof.test_id, proof.base_commit, proof.head) == (TEST, BASE, HEAD)
    assert (proof.base_outcome, proof.head_outcome) == ("failed", "passed")
    assert proof.base_output == "base printed\nline two"
    assert proof.head_output == "head printed"
    assert proof.passed and proof.reason is None


def test_a_failed_proof_records_its_distinct_reason(project: Project) -> None:
    _repair(project)
    _phase(project, ["wrong-result"])

    record = _prove(project, _replay("passes-on-base", base="passed"))

    proof = read_proof(read_check_runs([record])[0])
    assert not proof.passed
    assert proof.reason == "passes-on-base"
    assert "passes on the base" in proof.detail
    assert record["payload"]["result"] == "fail"


def test_a_proof_body_that_does_not_read_names_the_record(project: Project) -> None:
    _repair(project)
    _phase(project, ["wrong-result"])
    record = _prove(project, _replay())
    broken = project.create(
        record_type="tuner:check-run",
        subject="fix:repair-wrong-result",
        payload={**record["payload"]},
        body="no sections here",
    )

    with pytest.raises(RecordShapeError, match=broken["id"]):
        proof_runs([broken], "fix")


def _terms(project: Project, head: str = HEAD) -> list[gate.Term]:
    records = project.records()
    phase = current_phase_model("fix", records)
    assert phase is not None
    return gate.repair_proof_terms(records, phase, head)


def test_the_gate_has_one_term_for_each_regression_repair(project: Project) -> None:
    _repair(project, "first", regression_test=TEST)
    _repair(project, "second", regression_test=TEST)
    _repair(project, "visual-one", proof="visual")
    _phase(project, ["first", "second", "visual-one"])

    terms = _terms(project)

    assert [term.name for term in terms] == ["repair-proof:first", "repair-proof:second"]
    assert not any(term.holds for term in terms)


def test_a_passing_proof_of_the_current_test_at_the_reviewed_head_holds(project: Project) -> None:
    _repair(project, regression_test=TEST)
    _phase(project, ["wrong-result"])
    _prove(project, _replay())

    (term,) = _terms(project)

    assert term.holds


@pytest.mark.parametrize(
    ("replay", "head", "detail"),
    [
        (None, HEAD, "no regression proof of repair wrong-result"),
        (_replay(test="tests/test_other.py::test_add"), HEAD, "not the test"),
        (_replay(head=LATER), HEAD, "covers the head"),
        (_replay("fails-on-head", on_head="failed"), HEAD, "failed: fails-on-head"),
        (_replay("timeout", on_head="timeout"), HEAD, "failed: timeout"),
        (_replay(), "", "no review check-run"),
    ],
)
def test_a_missing_failed_or_out_of_date_proof_does_not_hold(
    project: Project, replay: RegressionReplay | None, head: str, detail: str
) -> None:
    _repair(project, regression_test=TEST)
    _phase(project, ["wrong-result"])
    if replay is not None:
        _prove(project, replay)

    (term,) = _terms(project, head)

    assert not term.holds
    assert detail in term.detail


def test_the_latest_proof_at_the_head_decides(project: Project) -> None:
    repair = _repair(project, regression_test=TEST)
    _phase(project, ["wrong-result"])
    _prove(project, _replay("fails-on-head", on_head="failed"))
    _prove(project, _replay())
    holds = proof_status(repair, proof_runs(project.records(), "fix"), _covers(HEAD))
    _prove(project, _replay("fails-on-head", on_head="failed"))
    fails = proof_status(repair, proof_runs(project.records(), "fix"), _covers(HEAD))

    assert holds.holds
    assert not fails.holds


def test_a_proof_for_a_changed_test_id_is_out_of_date(project: Project) -> None:
    repair = _repair(project, regression_test=TEST)
    _phase(project, ["wrong-result"])
    _prove(project, _replay())
    newer = project.update(repair.record["id"], payload={"regression_test": "tests/t.py::t"})

    assert not proof_status(
        read_repair(newer), proof_runs(project.records(), "fix"), _covers(HEAD)
    ).holds


def test_a_recorded_proof_is_reused_only_for_the_same_test_and_base(project: Project) -> None:
    repair = _repair(project, regression_test=TEST)
    _phase(project, ["wrong-result"])
    _prove(project, _replay())
    proofs = proof_runs(project.records(), "fix")

    assert reusable_proof(proofs, repair, HEAD, BASE) is not None
    assert reusable_proof(proofs, repair, HEAD, "d" * 40) is None
    assert reusable_proof(proofs, repair, LATER, BASE) is None


def test_the_latest_proof_is_the_last_one_written(project: Project) -> None:
    _repair(project, regression_test=TEST)
    _phase(project, ["wrong-result"])
    _prove(project, _replay("passes-on-base", base="passed"))
    _prove(project, _replay())

    latest = latest_proof(project.records(), "fix", "wrong-result")

    assert latest is not None and latest.passed


def test_another_proof_method_gets_a_sign_off_term_and_no_proof_term(project: Project) -> None:
    _repair(project, "slow-walk", proof="visual")
    _repair(project, "tested", regression_test=TEST)
    _phase(project, ["slow-walk", "tested"])
    records = project.records()
    phase = current_phase_model("fix", records)
    assert phase is not None

    terms = gate.sign_off_terms(records, phase, _covers(HEAD))

    assert [(term.name, term.holds) for term in terms] == [("repair-sign-off:slow-walk", False)]
    assert "slow-walk" in terms[0].detail
    assert "sign-off" in terms[0].detail


def test_a_sign_off_at_the_head_holds(project: Project) -> None:
    repair = _repair(project, proof="visual")
    _phase(project, ["wrong-result"])
    sign_off(project, "wrong-result", phase="fix", revision=HEAD, signed_by="Pat")

    status = sign_off_status(
        repair, sign_offs(project.records(), "fix", "wrong-result"), _covers(HEAD)
    )

    assert status.holds
    assert not sign_off_status(
        repair, sign_offs(project.records(), "fix", "wrong-result"), _covers(LATER)
    ).holds


def _manual(project: Project, **overrides: str) -> None:
    payload: JsonObject = {
        "repair": "wrong-result",
        "criterion_id": "fix:repair-wrong-result",
        "revision": HEAD,
        "effort": "workflow",
        "phase": "fix",
        "method": "manual",
        "result": "pass",
        "signed_by": "Pat",
        "trigger": "phase-verify",
        **overrides,
    }
    project.create(
        record_type="tuner:check-run", subject="fix:repair-wrong-result", payload=payload
    )


@pytest.mark.parametrize(
    "overrides",
    [{"signed_by": "  "}, {"result": "fail"}, {"phase": "elsewhere"}, {"repair": "other"}],
)
def test_an_unsigned_failing_or_foreign_sign_off_is_ignored(
    project: Project, overrides: dict[str, str]
) -> None:
    repair = _repair(project, proof="visual")
    _phase(project, ["wrong-result"])
    _repair(project, "other", proof="visual")
    _manual(project, **overrides)

    signed = sign_offs(project.records(), "fix", "wrong-result")

    assert not sign_off_status(repair, signed, _covers(HEAD)).holds


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _commit(root: Path, name: str, text: str = "x") -> str:
    (root / name).write_text(text, encoding="utf-8")
    _git(root, "add", name)
    _git(root, "commit", "-qm", name)
    return _git(root, "rev-parse", "HEAD")


def test_a_sign_off_survives_changes_that_only_come_from_the_base(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _commit(repo, "base.txt")
    _git(repo, "checkout", "-q", "-b", "phase/fix")
    signed = _commit(repo, "phase.txt")
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "elsewhere.txt")
    _git(repo, "checkout", "-q", "phase/fix")
    _git(repo, "merge", "-q", "--no-edit", "main")
    merged = _git(repo, "rev-parse", "HEAD")
    place = LandingPlace(repo, repo, "phase/fix", "main")

    assert gate.sign_off_covers(place, merged)(signed)

    changed = _commit(repo, "phase.txt", "changed after the sign-off")

    assert not gate.sign_off_covers(place, changed)(signed)
    assert gate.sign_off_covers(place, changed)(changed)


def test_a_sign_off_does_not_cover_a_head_it_does_not_precede(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    first = _commit(repo, "base.txt")
    _git(repo, "checkout", "-q", "-b", "phase/fix")
    head = _commit(repo, "phase.txt")
    _git(repo, "checkout", "-q", "-b", "phase/other", first)
    stranger = _commit(repo, "stranger.txt")
    place = LandingPlace(repo, repo, "phase/fix", "main")

    assert not gate.sign_off_covers(place, head)(stranger)


@pytest.mark.parametrize(
    ("kwargs", "problem", "expected"),
    [
        ({}, None, "needs a repro or an approved exception and a regression_test"),
        ({"exception": "x", "exception_approved_by": "y"}, None, "needs a regression_test"),
        (
            {"exception": "x", "exception_approved_by": "y", "regression_test": TEST},
            "a pytest runner",
            "needs a pytest runner",
        ),
    ],
)
def test_start_names_each_repair_and_what_it_lacks(
    project: Project, kwargs: dict[str, str], problem: str | None, expected: str
) -> None:
    open_repair(
        project,
        "wrong-result",
        title="Wrong result",
        source="manual",
        observed="o",
        expected="e",
        fields={"effort": "workflow", **kwargs},
    )
    record = project.find("score:repair", "wrong-result")
    assert record is not None

    (line,) = start_problems([read_repair(record)], problem)

    assert line.startswith("repair wrong-result ")
    assert expected in line


def test_start_accepts_a_repair_that_can_be_proven(project: Project) -> None:
    repair = _repair(project, regression_test=TEST)
    visual = _repair(project, "visual", proof="visual")

    assert start_problems([repair, visual], None) == []


def test_start_refuses_an_unapproved_exception(project: Project) -> None:
    repair = replace(
        _repair(project, regression_test=TEST),
        repro=None,
        exception="no repro",
        exception_approved_by=None,
    )

    (line,) = start_problems([repair], None)

    assert "approved exception" in line


def test_the_repair_brief_reads_a_proof_by_its_phase(project: Project) -> None:
    _repair(project)
    _phase(project, ["wrong-result"])
    repro = project.create(
        record_type="tuner:check-run",
        subject="repair:wrong-result",
        payload={
            "repair": "wrong-result",
            "criterion_id": "repair:wrong-result",
            "effort": "workflow",
            "revision": HEAD,
            "method": "check",
            "signed_by": "t",
            "result": "fail",
        },
    )
    proof = project.create(
        record_type="tuner:check-run",
        subject="repair:repair-wrong-result",
        payload={
            "repair": "wrong-result",
            "criterion_id": "repair:repair-wrong-result",
            "effort": "workflow",
            "phase": "repair",
            "trigger": "phase-verify",
            "revision": HEAD,
            "method": "check",
            "signed_by": "t",
            "result": "fail",
        },
    )
    records = [repro, proof]

    named_repair = _store_failures(records, "repair")
    named_slug = _store_failures(records, "wrong-result")

    assert "repair:repair-wrong-result" in named_repair
    assert "repair:wrong-result" not in named_repair
    assert named_slug == "_None recorded._"


@pytest.mark.parametrize(
    ("runner", "expected"),
    [
        (["python", "-m", "pytest", "{tests}", "--junitxml={report}"], None),
        (["python", "-m", "pytest", "--junitxml={report}"], "{tests}"),
        (["python", "-m", "pytest", "{tests}"], "JUnit"),
        (["python", "-m", "unittest", "{tests}", "{report}"], "pytest"),
    ],
)
def test_the_runner_must_be_a_pytest_runner_with_a_report(
    runner: list[str], expected: str | None
) -> None:
    problem = runner_problem(runner)

    if expected is None:
        assert problem is None
    else:
        assert problem is not None and expected in problem

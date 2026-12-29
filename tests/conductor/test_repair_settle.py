from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
from conductor_support import CLOSE_PHASE, FakeStates, Landed, _commit, _git, make_landed

from orchestra.canon.types import JsonObject
from orchestra.conductor.phases.progress import close, repair_settle
from orchestra.conductor.phases.progress.repair_settle import (
    settle_check_repairs,
    settle_merged_phase,
)
from orchestra.conductor.verification.repair_proof import record_proof
from orchestra.conductor.verification.repair_records import open_repair, sign_off
from orchestra.score.planning.repair import Repair, read_repair
from orchestra.stage import ingest
from orchestra.stage.ingest import ingest_results
from orchestra.tools.version import Version
from orchestra.tuner.meta.regression_replay import Reason, RegressionReplay, RunResult

TEST = "tests/test_add.py::test_add"
BASE = "c" * 40
EXCEPTION = {"exception": "No repro", "exception_approved_by": "Pat"}


@dataclass
class MergedStates(FakeStates):
    merge_commit: str = ""

    def merge_commit_sha(self, number: int) -> str:
        return self.merge_commit


@pytest.fixture
def landed(tmp_path: Path) -> Landed:
    return make_landed(tmp_path)


def _repair(landed: Landed, slug: str, **fields: str) -> Repair:
    project = landed.project
    open_repair(
        project,
        slug,
        title=slug,
        source=fields.pop("source", "manual"),
        observed="Zero.",
        expected="One.",
        fields={"effort": "alpha", **EXCEPTION, **fields},
    )
    record = project.find("score:repair", slug)
    assert record is not None
    return read_repair(record)


def _link(landed: Landed, *slugs: str) -> None:
    phase = landed.project.resolve("score:phase", CLOSE_PHASE)
    landed.project.update(phase["id"], payload={"repairs": [*slugs]})


def _merge(landed: Landed) -> MergedStates:
    _git(landed.repo, "checkout", "-q", "main")
    sha = _commit(landed.repo, "merged.txt")
    return MergedStates("MERGED", landed.head, merge_commit=sha)


def _prove(landed: Landed, slug: str, reason: Reason | None = None) -> None:
    replay = RegressionReplay(
        TEST,
        BASE,
        landed.head,
        RunResult("failed" if reason is None else "passed", "base"),
        RunResult("passed", "head"),
        reason,
    )
    record_proof(
        landed.project,
        phase=CLOSE_PHASE,
        effort="alpha",
        repair=slug,
        replay=replay,
        duration_s=1,
    )


def _state(landed: Landed, slug: str) -> Repair:
    record = landed.project.find("score:repair", slug)
    assert record is not None
    return read_repair(record)


def _check_run(landed: Landed, check: str, revision: str, result: str = "pass") -> None:
    payload: JsonObject = {
        "criterion_id": check,
        "revision": revision,
        "effort": "alpha",
        "method": "check",
        "signed_by": "ci",
        "result": result,
        "check": check,
        "trigger": "post-merge",
    }
    landed.project.create(record_type="tuner:check-run", subject="main", payload=payload)


def test_a_merged_phase_with_a_passing_proof_fixes_its_repair(landed: Landed) -> None:
    _repair(landed, "wrong-result", regression_test=TEST)
    _link(landed, "wrong-result")
    _prove(landed, "wrong-result")
    states = _merge(landed)

    result = close.close_phase(landed.project, landed.repo, CLOSE_PHASE, states)

    repair = _state(landed, "wrong-result")
    assert (repair.resolution, repair.merge_commit) == ("fixed", states.merge_commit)
    assert result.repairs == ("repair wrong-result: fixed",)
    assert landed.project.validate() == []


def test_a_merged_phase_without_a_valid_proof_closes_and_leaves_the_repair_open(
    landed: Landed,
) -> None:
    _repair(landed, "wrong-result", regression_test=TEST)
    _link(landed, "wrong-result")
    _prove(landed, "wrong-result", "passes-on-base")
    states = _merge(landed)

    result = close.close_phase(landed.project, landed.repo, CLOSE_PHASE, states)

    repair = _state(landed, "wrong-result")
    assert repair.resolution is None
    assert repair.merge_commit == states.merge_commit
    assert landed.project.resolve("score:phase", CLOSE_PHASE)["lifecycle_state"] == "done"
    assert len(result.repairs) == 1
    assert "left open" in result.repairs[0] and "passes-on-base" in result.repairs[0]


def test_a_repair_with_another_proof_method_needs_the_sign_off_for_the_merged_head(
    landed: Landed,
) -> None:
    _repair(landed, "slow-walk", proof="visual")
    _link(landed, "slow-walk")
    states = _merge(landed)

    first = close.close_phase(landed.project, landed.repo, CLOSE_PHASE, states)
    assert _state(landed, "slow-walk").resolution is None
    assert "sign-off" in first.repairs[0]

    sign_off(landed.project, "slow-walk", phase=CLOSE_PHASE, revision=landed.head, signed_by="Pat")
    second = close.close_phase(landed.project, landed.repo, CLOSE_PHASE, states)

    assert _state(landed, "slow-walk").resolution == "fixed"
    assert second.repairs == ("repair slow-walk: fixed",)


def test_a_sign_off_at_the_merged_head_fixes_the_repair_at_close(landed: Landed) -> None:
    _repair(landed, "slow-walk", proof="visual")
    _link(landed, "slow-walk")
    sign_off(landed.project, "slow-walk", phase=CLOSE_PHASE, revision=landed.head, signed_by="Pat")

    close.close_phase(landed.project, landed.repo, CLOSE_PHASE, _merge(landed))

    assert _state(landed, "slow-walk").resolution == "fixed"


def test_a_sign_off_for_another_head_does_not_fix_the_repair(landed: Landed) -> None:
    _repair(landed, "slow-walk", proof="visual")
    _link(landed, "slow-walk")
    sign_off(landed.project, "slow-walk", phase=CLOSE_PHASE, revision="e" * 40, signed_by="Pat")

    close.close_phase(landed.project, landed.repo, CLOSE_PHASE, _merge(landed))

    assert _state(landed, "slow-walk").resolution is None


def test_a_second_close_changes_nothing(landed: Landed) -> None:
    _repair(landed, "wrong-result", regression_test=TEST)
    _link(landed, "wrong-result")
    _prove(landed, "wrong-result")
    states = _merge(landed)
    close.close_phase(landed.project, landed.repo, CLOSE_PHASE, states)
    token = landed.project.change_token()

    again = close.close_phase(landed.project, landed.repo, CLOSE_PHASE, states)

    assert again.repairs == ()
    assert landed.project.change_token() == token


def test_a_phase_without_open_repairs_never_asks_for_the_merge_commit(landed: Landed) -> None:
    class Plain:
        def pull_request_state(self, number: int) -> tuple[str, str]:
            return "MERGED", landed.head

    result = close.close_phase(landed.project, landed.repo, CLOSE_PHASE, Plain())

    assert result.ready and result.repairs == ()


def test_a_client_that_cannot_read_the_merge_commit_is_an_error_when_repairs_wait(
    landed: Landed,
) -> None:
    _repair(landed, "wrong-result", regression_test=TEST)
    _link(landed, "wrong-result")

    with pytest.raises(close.CloseError, match="merge commit"):
        close.close_phase(landed.project, landed.repo, CLOSE_PHASE, landed.states("MERGED"))


def test_a_repair_from_a_check_waits_for_that_check_on_main_when_close_runs_first(
    landed: Landed,
) -> None:
    _repair(landed, "unit-fails", source="check:unit", regression_test=TEST)
    _link(landed, "unit-fails")
    _prove(landed, "unit-fails")
    states = _merge(landed)

    result = close.close_phase(landed.project, landed.repo, CLOSE_PHASE, states)

    waiting = _state(landed, "unit-fails")
    assert (waiting.resolution, waiting.merge_commit) == (None, states.merge_commit)
    assert "waiting for check unit" in result.repairs[0]

    after = _commit(landed.repo, "after.txt")
    _check_run(landed, "unit", after)
    settled = settle_check_repairs(landed.project, landed.repo)

    assert [item.fixed for item in settled] == [True]
    assert _state(landed, "unit-fails").resolution == "fixed"
    assert settle_check_repairs(landed.project, landed.repo) == ()


def test_a_repair_from_a_check_is_fixed_by_close_when_ingest_ran_first(landed: Landed) -> None:
    _repair(landed, "unit-fails", source="check:unit", regression_test=TEST)
    _link(landed, "unit-fails")
    _prove(landed, "unit-fails")
    states = _merge(landed)
    _check_run(landed, "unit", _commit(landed.repo, "after.txt"))
    assert settle_check_repairs(landed.project, landed.repo) == ()
    assert _state(landed, "unit-fails").resolution is None

    close.close_phase(landed.project, landed.repo, CLOSE_PHASE, states)

    assert _state(landed, "unit-fails").resolution == "fixed"


@pytest.mark.parametrize("trigger", ["phase-verify", "task-close"])
def test_a_check_run_off_main_does_not_settle_the_repair(landed: Landed, trigger: str) -> None:
    _repair(landed, "unit-fails", source="check:unit", regression_test=TEST)
    _link(landed, "unit-fails")
    _prove(landed, "unit-fails")
    states = _merge(landed)
    close.close_phase(landed.project, landed.repo, CLOSE_PHASE, states)
    payload: JsonObject = {
        "criterion_id": "unit",
        "revision": _commit(landed.repo, "after.txt"),
        "effort": "alpha",
        "method": "check",
        "signed_by": "ci",
        "result": "pass",
        "check": "unit",
        "trigger": trigger,
    }
    landed.project.create(record_type="tuner:check-run", subject="elsewhere", payload=payload)

    assert [item.fixed for item in settle_check_repairs(landed.project, landed.repo)] == [False]


def test_a_check_source_repair_waits_for_main_when_the_phase_lands_on_a_milestone(
    landed: Landed, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    phase = landed.project.resolve("score:phase", CLOSE_PHASE)
    body = str(phase.get("body") or "").replace(
        "## Landing\n", "## Landing\n\n- Base: milestone/one\n", 1
    )
    landed.project.update(phase["id"], body=body)
    _repair(landed, "unit-fails", source="check:unit", regression_test=TEST)
    _link(landed, "unit-fails")
    _prove(landed, "unit-fails")
    _git(landed.repo, "update-ref", "refs/remotes/origin/main", "main")
    _git(landed.repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    _git(landed.repo, "branch", "milestone/one")
    _git(landed.repo, "checkout", "-q", "milestone/one")
    merge_commit = _commit(landed.repo, "merged.txt")
    states = MergedStates("MERGED", landed.head, merge_commit=merge_commit)
    _git(landed.repo, "checkout", "-q", "main")

    result = close.close_phase(landed.project, landed.repo, CLOSE_PHASE, states)
    waiting = _state(landed, "unit-fails")
    assert waiting.resolution is None
    assert "waiting for check unit to pass on main" in result.repairs[0]

    _git(landed.repo, "checkout", "-q", "milestone/one")
    milestone_tip = _commit(landed.repo, "on-milestone.txt")
    _check_run(landed, "unit", milestone_tip)
    monkeypatch.setattr(ingest, "ingest_bundles", lambda *args: [])
    monkeypatch.setattr(ingest, "bundle_check_runs", lambda *args: [])
    bundle = tmp_path / "bundle.json"
    bundle.write_text("[]", encoding="utf-8")
    (settlement,) = ingest_results(landed.project, landed.repo, bundle).repairs
    assert not settlement.fixed
    assert settlement.line() == (
        f"repair unit-fails: left open, waiting for check unit to pass on main at a commit "
        f"that contains {merge_commit}"
    )
    assert _state(landed, "unit-fails").resolution is None

    _git(landed.repo, "update-ref", "refs/remotes/origin/main", milestone_tip)
    (settlement,) = ingest_results(landed.project, landed.repo, bundle).repairs
    assert settlement.fixed
    assert _state(landed, "unit-fails").resolution == "fixed"


@pytest.mark.parametrize("main_moved", [False, True])
def test_a_milestone_repair_settles_after_the_milestone_is_squash_merged(
    landed: Landed, main_moved: bool
) -> None:
    phase = landed.project.resolve("score:phase", CLOSE_PHASE)
    body = str(phase.get("body") or "").replace(
        "## Landing\n", "## Landing\n\n- Base: milestone/one\n", 1
    )
    landed.project.update(phase["id"], body=body)
    _repair(landed, "unit-fails", source="check:unit", regression_test=TEST)
    _link(landed, "unit-fails")
    _prove(landed, "unit-fails")
    _git(landed.repo, "checkout", "-q", "-b", "milestone/one", "main")
    merge_commit = _commit(landed.repo, "merged.txt")
    _commit(landed.repo, "later.txt")
    _git(landed.repo, "checkout", "-q", "main")
    close.close_phase(
        landed.project,
        landed.repo,
        CLOSE_PHASE,
        MergedStates("MERGED", landed.head, merge_commit=merge_commit),
    )
    if main_moved:
        _check_run(landed, "unit", _commit(landed.repo, "elsewhere.txt"))
        assert [item.fixed for item in settle_check_repairs(landed.project, landed.repo)] == [False]

    _git(landed.repo, "merge", "-q", "--squash", "milestone/one")
    _git(landed.repo, "commit", "-qm", "milestone")
    (landed.repo / "merged.txt").write_text("changed later", encoding="utf-8")
    _git(landed.repo, "commit", "-qam", "later change")
    _check_run(landed, "unit", _git(landed.repo, "rev-parse", "HEAD"))

    assert [item.fixed for item in settle_check_repairs(landed.project, landed.repo)] == [True]


@pytest.mark.parametrize("merge_tree", [True, False])
@pytest.mark.parametrize("keep_branch", [True, False])
def test_a_milestone_repair_settles_when_main_also_edited_the_same_file(
    landed: Landed, monkeypatch: pytest.MonkeyPatch, merge_tree: bool, keep_branch: bool
) -> None:
    if not merge_tree:
        monkeypatch.setattr(repair_settle, "_MERGE_TREE", Version(999, 0))
    phase = landed.project.resolve("score:phase", CLOSE_PHASE)
    body = str(phase.get("body") or "").replace(
        "## Landing\n", "## Landing\n\n- Base: milestone/one\n", 1
    )
    landed.project.update(phase["id"], body=body)
    _repair(landed, "unit-fails", source="check:unit", regression_test=TEST)
    _link(landed, "unit-fails")
    _prove(landed, "unit-fails")
    shared = landed.repo / "shared.txt"
    lines = [f"line {index}\n" for index in range(20)]

    def write(index: int, text: str) -> str:
        lines[index] = text
        shared.write_text("".join(lines), encoding="utf-8")
        _git(landed.repo, "add", "shared.txt")
        _git(landed.repo, "commit", "-qm", text.strip())
        return _git(landed.repo, "rev-parse", "HEAD")

    _git(landed.repo, "checkout", "-q", "main")
    write(0, "start\n")
    _git(landed.repo, "checkout", "-q", "-b", "milestone/one")
    merge_commit = write(2, "phase\n")
    write(2, "later phase\n")
    _git(landed.repo, "checkout", "-q", "main")
    close.close_phase(
        landed.project,
        landed.repo,
        CLOSE_PHASE,
        MergedStates("MERGED", landed.head, merge_commit=merge_commit),
    )
    lines[2] = "line 2\n"
    _check_run(landed, "unit", write(16, "main\n"))
    assert [item.fixed for item in settle_check_repairs(landed.project, landed.repo)] == [False]

    _git(landed.repo, "merge", "-q", "--squash", "milestone/one")
    _git(landed.repo, "commit", "-qm", "milestone")
    if not keep_branch:
        _git(landed.repo, "branch", "-D", "milestone/one")
        _git(landed.repo, "reflog", "expire", "--expire=now", "--all")
    _check_run(landed, "unit", _git(landed.repo, "rev-parse", "HEAD"))

    assert [item.fixed for item in settle_check_repairs(landed.project, landed.repo)] == [True]


def test_a_milestone_repair_settles_after_main_reverts_a_synced_change(landed: Landed) -> None:
    phase = landed.project.resolve("score:phase", CLOSE_PHASE)
    body = str(phase.get("body") or "").replace(
        "## Landing\n", "## Landing\n\n- Base: milestone/one\n", 1
    )
    landed.project.update(phase["id"], body=body)
    _repair(landed, "unit-fails", source="check:unit", regression_test=TEST)
    _link(landed, "unit-fails")
    _prove(landed, "unit-fails")
    repo = landed.repo
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "other.txt")
    _git(repo, "checkout", "-q", "-b", "milestone/one")
    merge_commit = _commit(repo, "merged.txt")
    _git(repo, "checkout", "-q", "main")
    close.close_phase(
        landed.project,
        repo,
        CLOSE_PHASE,
        MergedStates("MERGED", landed.head, merge_commit=merge_commit),
    )
    (repo / "other.txt").write_text("changed", encoding="utf-8")
    _git(repo, "commit", "-qam", "change other")
    _git(repo, "checkout", "-q", "milestone/one")
    _git(repo, "merge", "-q", "--no-edit", "main")
    (repo / "merged.txt").write_text("rewritten", encoding="utf-8")
    _git(repo, "commit", "-qam", "rewrite")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "revert", "--no-edit", "HEAD")
    _check_run(landed, "unit", _git(repo, "rev-parse", "HEAD"))
    assert [item.fixed for item in settle_check_repairs(landed.project, repo)] == [False]

    _git(repo, "merge", "-q", "--squash", "milestone/one")
    _git(repo, "commit", "-qm", "milestone")
    _check_run(landed, "unit", _git(repo, "rev-parse", "HEAD"))

    assert [item.fixed for item in settle_check_repairs(landed.project, repo)] == [True]


def test_a_merge_commit_that_is_not_fetched_yet_leaves_the_repair_open(landed: Landed) -> None:
    _repair(landed, "unit-fails", source="check:unit", regression_test=TEST)
    _link(landed, "unit-fails")
    _prove(landed, "unit-fails")
    _git(landed.repo, "checkout", "-q", "main")
    _check_run(landed, "unit", _git(landed.repo, "rev-parse", "HEAD"))
    unfetched = "d" * 40

    result = close.close_phase(
        landed.project,
        landed.repo,
        CLOSE_PHASE,
        MergedStates("MERGED", landed.head, merge_commit=unfetched),
    )

    assert "waiting for check unit to pass on main" in result.repairs[0]
    assert _state(landed, "unit-fails").merge_commit == unfetched


def test_without_origin_head_a_repair_settles_on_its_landing_base(landed: Landed) -> None:
    phase = landed.project.resolve("score:phase", CLOSE_PHASE)
    body = str(phase.get("body") or "").replace("## Landing\n", "## Landing\n\n- Base: trunk\n", 1)
    landed.project.update(phase["id"], body=body)
    _repair(landed, "unit-fails", source="check:unit", regression_test=TEST)
    _link(landed, "unit-fails")
    _prove(landed, "unit-fails")
    _git(landed.repo, "branch", "-m", "main", "trunk")
    _git(landed.repo, "checkout", "-q", "trunk")
    states = MergedStates("MERGED", landed.head, merge_commit=_commit(landed.repo, "merged.txt"))

    result = close.close_phase(landed.project, landed.repo, CLOSE_PHASE, states)
    assert "waiting for check unit to pass on trunk" in result.repairs[0]
    _check_run(landed, "unit", _commit(landed.repo, "after.txt"))

    assert [item.fixed for item in settle_check_repairs(landed.project, landed.repo)] == [True]


def test_a_repair_from_a_check_settles_on_the_renamed_default_branch(
    landed: Landed,
) -> None:
    phase = landed.project.resolve("score:phase", CLOSE_PHASE)
    body = str(phase.get("body") or "").replace("## Landing\n", "## Landing\n\n- Base: trunk\n", 1)
    landed.project.update(phase["id"], body=body)
    _repair(landed, "unit-fails", source="check:unit", regression_test=TEST)
    _link(landed, "unit-fails")
    _prove(landed, "unit-fails")
    _git(landed.repo, "branch", "-m", "main", "trunk")
    _git(landed.repo, "checkout", "-q", "trunk")
    merge_commit = _commit(landed.repo, "merged.txt")
    states = MergedStates("MERGED", landed.head, merge_commit=merge_commit)
    _git(landed.repo, "update-ref", "refs/remotes/origin/trunk", merge_commit)
    _git(landed.repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    _git(landed.repo, "checkout", "-qb", "other")

    result = close.close_phase(landed.project, landed.repo, CLOSE_PHASE, states)
    assert "waiting for check unit to pass on trunk" in result.repairs[0]
    check_revision = _commit(landed.repo, "after.txt")
    _check_run(landed, "unit", check_revision)
    assert [item.fixed for item in settle_check_repairs(landed.project, landed.repo)] == [False]

    _git(landed.repo, "update-ref", "refs/remotes/origin/trunk", check_revision)
    assert [item.fixed for item in settle_check_repairs(landed.project, landed.repo)] == [True]
    assert _state(landed, "unit-fails").resolution == "fixed"


def test_a_passing_area_check_on_a_branch_off_main_does_not_settle_the_repair(
    landed: Landed,
) -> None:
    _repair(landed, "unit-fails", source="check:unit", regression_test=TEST)
    _link(landed, "unit-fails")
    _prove(landed, "unit-fails")
    close.close_phase(landed.project, landed.repo, CLOSE_PHASE, _merge(landed))
    _git(landed.repo, "checkout", "-q", "-b", "another-branch")
    _check_run(landed, "unit", _commit(landed.repo, "off-main.txt"))

    assert [item.fixed for item in settle_check_repairs(landed.project, landed.repo)] == [False]
    assert _state(landed, "unit-fails").resolution is None


def test_a_check_run_on_a_commit_without_the_merge_does_not_settle_the_repair(
    landed: Landed,
) -> None:
    _repair(landed, "unit-fails", source="check:unit", regression_test=TEST)
    _link(landed, "unit-fails")
    _prove(landed, "unit-fails")
    before = _git(landed.repo, "rev-parse", "main")
    states = _merge(landed)
    close.close_phase(landed.project, landed.repo, CLOSE_PHASE, states)
    _check_run(landed, "unit", before)
    _check_run(landed, "unit", _commit(landed.repo, "after.txt"), "fail")

    assert [item.fixed for item in settle_check_repairs(landed.project, landed.repo)] == [False]
    assert _state(landed, "unit-fails").resolution is None


def test_ingest_settles_the_repairs_that_wait_for_a_check(
    landed: Landed, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _repair(landed, "unit-fails", source="check:unit", regression_test=TEST)
    _link(landed, "unit-fails")
    _prove(landed, "unit-fails")
    close.close_phase(landed.project, landed.repo, CLOSE_PHASE, _merge(landed))
    _check_run(landed, "unit", _commit(landed.repo, "after.txt"))
    monkeypatch.setattr(ingest, "ingest_bundles", lambda *args: [])
    monkeypatch.setattr(ingest, "bundle_check_runs", lambda *args: [])
    monkeypatch.setattr(ingest, "failure_findings", lambda *args: [])
    bundle = tmp_path / "bundle.json"
    bundle.write_text("[]", encoding="utf-8")

    ingest_results(landed.project, landed.repo, bundle)

    assert _state(landed, "unit-fails").resolution == "fixed"


def test_settling_a_phase_directly_reports_each_repair(landed: Landed) -> None:
    _repair(landed, "first", regression_test=TEST)
    _repair(landed, "second", proof="visual")
    _link(landed, "first", "second")
    _prove(landed, "first")
    states = _merge(landed)
    close.close_phase(landed.project, landed.repo, CLOSE_PHASE, states)

    settled = settle_merged_phase(
        landed.project,
        landed.repo,
        CLOSE_PHASE,
        merged_head=landed.head,
        merge_commit=states.merge_commit,
    )

    assert [(item.repair, item.fixed) for item in settled] == [("second", False)]

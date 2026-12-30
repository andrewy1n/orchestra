"""M6: a blocking check counts only when it ran on the exact clean head, and CI is read at the PR head."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_verification_plan import BASE, HEAD, _blueprint, _check_run, _config, _phase

from orchestra.canon.types import JsonValue, Record
from orchestra.conductor.landing.github_evidence import GitHubActionsAdapter
from orchestra.conductor.landing.merge_evidence import (
    CheckEvidence,
    EvidenceError,
    EvidenceRequest,
    EvidenceSnapshot,
    RequiredCheck,
)
from orchestra.conductor.verification.evidence.head_evidence import EvidenceIndex, check_at_head
from orchestra.conductor.verification.levels.level_bundle import require_clean_head
from orchestra.conductor.verification.plan import Obligation, resolve_verification_plan
from orchestra.conductor.verification.policy import dirty_pass_decision
from orchestra.config.project_config import CheckSpec, LevelSpec, ProjectConfig
from orchestra.tools import Git
from orchestra.tools.github import GitHubGh

STALE = "0123456789abcdef01"
PR_HEAD = "a" * 40
OTHER_SHA = "b" * 40
PR_URL = "https://github.com/owner/repo/pull/7"
RUN_URL = "https://github.com/owner/repo/actions/runs/42"
REQUIRED = RequiredCheck("test", "42")


def _config_with_block_unit() -> ProjectConfig:
    checks = {
        "unit": CheckSpec(
            id="unit",
            kind="dynamic",
            command="pytest",
            dimension="regression",
            fidelity="unit",
            disposition="block",
        )
    }
    levels = {"phase": LevelSpec(name="phase", trigger="phase-verify", budget=60, checks=("unit",))}
    return _config(checks, levels)


def _run_at(record_id: str, revision: str, result: str = "pass") -> Record:
    run = _check_run(record_id, criterion="unit", check="unit", result=result)
    payload = run["payload"]
    assert isinstance(payload, dict)
    payload["revision"] = revision
    return run


def _unit_obligation(runs: list[Record]) -> Obligation:
    plan = resolve_verification_plan(
        config=_config_with_block_unit(),
        records=runs,
        phase=_phase(),
        blueprint=_blueprint(),
        changed_paths=["orchestra/billing/charge.py"],
        head=HEAD,
        base=BASE,
    )
    return next(ob for ob in plan.obligations if ob.id == "check:unit")


def test_block_obligation_with_only_a_stale_sha_pass_is_not_run() -> None:
    obligation = _unit_obligation([_run_at("rec-stale", STALE)])

    assert obligation.disposition == "block"
    assert obligation.status == "not-run"
    assert obligation.evidence_ids == ()


def test_block_obligation_with_only_a_dirty_tree_pass_is_not_run() -> None:
    obligation = _unit_obligation([_run_at("rec-dirty", "dirty")])

    assert obligation.disposition == "block"
    assert obligation.status == "not-run"
    assert obligation.evidence_ids == ()


def test_stale_sha_pass_does_not_mask_a_failing_run_at_head() -> None:
    obligation = _unit_obligation([_run_at("rec-stale", STALE), _run_at("rec-head", HEAD, "fail")])

    assert obligation.status == "failed"
    assert obligation.evidence_ids == ("rec-head",)


def test_block_obligation_cites_only_the_run_at_head() -> None:
    obligation = _unit_obligation([_run_at("rec-stale", STALE), _run_at("rec-head", HEAD)])

    assert obligation.status == "passed"
    assert obligation.evidence_ids == ("rec-head",)


@pytest.mark.parametrize("revision", [STALE, "dirty"])
def test_check_at_head_rejects_a_run_recorded_at_another_revision(revision: str) -> None:
    index = EvidenceIndex([_run_at("rec-other", revision)])

    answer = check_at_head(index, "unit", "payments-api-unit", HEAD)

    assert not answer.holds
    assert answer.run is None


def test_dirty_tree_pass_is_refused_before_it_can_be_recorded() -> None:
    decision = dirty_pass_decision(
        dirty=True, result="pass", head=HEAD, diff_sha256="digest", allow_dirty=False
    )

    assert decision.refuse
    assert decision.revision == "dirty"


def test_level_bundle_requires_a_clean_worktree_at_the_requested_revision(tmp_path: Path) -> None:
    git = Git(tmp_path)
    git.run("init", "-q", "-b", "main")
    git.run("config", "user.email", "test@example.com")
    git.run("config", "user.name", "test")
    (tmp_path / "a.txt").write_text("one\n", encoding="utf-8")
    git.run("add", "a.txt")
    git.run("commit", "-qm", "first")
    first = git.head()
    (tmp_path / "a.txt").write_text("two\n", encoding="utf-8")
    git.run("commit", "-qam", "second")
    head = git.head()

    assert require_clean_head(tmp_path, head) == head
    with pytest.raises(ValueError, match="revision at HEAD"):
        require_clean_head(tmp_path, first)
    (tmp_path / "a.txt").write_text("three\n", encoding="utf-8")
    with pytest.raises(ValueError, match="clean worktree"):
        require_clean_head(tmp_path, head)


class _Commits:
    def __init__(self, runs_by_sha: dict[str, list[JsonValue]]) -> None:
        self.runs_by_sha = runs_by_sha
        self.requested: list[str] = []

    def api(self, _gh: GitHubGh, *args: str) -> JsonValue:
        if "graphql" in args:
            return {
                "data": {
                    "repository": {
                        "pullRequest": {
                            "state": "OPEN",
                            "headRefOid": PR_HEAD,
                            "baseRefName": "main",
                            "potentialMergeCommit": None,
                            "baseRef": {
                                "branchProtectionRule": {
                                    "requiresStatusChecks": True,
                                    "requiredStatusChecks": [
                                        {"context": "test", "app": {"databaseId": 42}}
                                    ],
                                }
                            },
                        }
                    }
                }
            }
        path = args[-1]
        if path.endswith("/rules/branches/main"):
            return [[]]
        self.requested.append(path)
        sha = path.split("/commits/")[1].split("/")[0]
        if "/check-runs?" in path:
            return [{"check_runs": self.runs_by_sha.get(sha, [])}]
        if "/status?" in path:
            return [{"statuses": []}]
        raise AssertionError(args)


def _actions_run(head_sha: str, conclusion: str = "success") -> JsonValue:
    return {
        "id": 43,
        "name": "test",
        "head_sha": head_sha,
        "app": {"id": 42},
        "conclusion": conclusion,
        "status": "completed",
        "details_url": RUN_URL,
    }


def _read_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, commits: _Commits
) -> EvidenceSnapshot:
    monkeypatch.setattr(GitHubGh, "_json", commits.api)
    return GitHubActionsAdapter().read(EvidenceRequest(tmp_path, PR_URL, {}))


def test_github_adapter_reads_check_runs_for_the_exact_pr_head_sha(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commits = _Commits({PR_HEAD: [_actions_run(PR_HEAD)], OTHER_SHA: [_actions_run(OTHER_SHA)]})

    snapshot = _read_snapshot(tmp_path, monkeypatch, commits)

    assert snapshot.head == PR_HEAD
    assert snapshot.results == (CheckEvidence(REQUIRED, "pass", PR_HEAD, RUN_URL),)
    assert commits.requested
    assert all(f"/commits/{PR_HEAD}/" in path for path in commits.requested)


def test_github_adapter_ignores_a_passing_result_recorded_for_another_sha(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commits = _Commits({OTHER_SHA: [_actions_run(OTHER_SHA)]})

    snapshot = _read_snapshot(tmp_path, monkeypatch, commits)

    assert snapshot.results == (CheckEvidence(REQUIRED, "missing", PR_HEAD),)


def test_github_adapter_rejects_a_check_run_that_reports_another_sha(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commits = _Commits({PR_HEAD: [_actions_run(OTHER_SHA)]})

    with pytest.raises(EvidenceError, match="different revision"):
        _read_snapshot(tmp_path, monkeypatch, commits)

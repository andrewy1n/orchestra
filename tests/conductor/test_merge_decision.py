from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from orchestra.canon.project_config import ProjectConfig, ProjectConfigError, load_project_config
from orchestra.canon.types import JsonObject
from orchestra.conductor.landing.gate import Term
from orchestra.conductor.landing.github_evidence import actions_check_ids
from orchestra.conductor.landing.merge_decision import added_migrations, decide_merge
from orchestra.conductor.landing.merge_evidence import (
    CheckEvidence,
    CheckState,
    EvidenceSnapshot,
    RequiredCheck,
)
from orchestra.conductor.landing.merge_request import (
    MergeRequestError,
    read_merge_request,
    remove_merge_request,
    write_merge_request,
)
from orchestra.tools.github import GitHubPullRequestDetails

HEAD = "a" * 40
OTHER = "b" * 40
PATH = "ui/page.py"
CHECK = RequiredCheck("CI")
PULL = GitHubPullRequestDetails(
    42, "https://github.com/owner/repo/pull/42", "OPEN", False, HEAD, "main", OTHER, "MERGEABLE"
)
PASS = EvidenceSnapshot(HEAD, (CHECK,), (CheckEvidence(CHECK, "pass", HEAD),))


def _config(tmp_path: Path, land: str) -> ProjectConfig:
    (tmp_path / "orchestra.toml").write_text(
        f"""[verify.unit]
runner = ["pytest", "{{tests}}", "--junitxml={{report}}"]

[land]
{land}
[checks.capture]
kind = "dynamic"
command = "false"
scope = ["ui/**"]

[review.visual]
check = "capture"
output_dir = ".suite/capture"
dashboard_url = "http://localhost:8765"

[verification.trust_surface]
paths = ["ui/**"]
""",
        encoding="utf-8",
    )
    return load_project_config(tmp_path)


@pytest.mark.parametrize(
    ("land", "expected"),
    [
        ("", {"trust-surface", "migration", "contract-deviation", "ui", "human-policy"}),
        ('merge = "auto"', {"trust-surface", "migration", "contract-deviation", "ui"}),
        ('ui = "auto"', {"trust-surface", "migration", "contract-deviation", "human-policy"}),
        ('merge = "auto"\nui = "auto"', {"trust-surface", "migration", "contract-deviation"}),
    ],
)
def test_human_reasons(tmp_path: Path, land: str, expected: set[str]) -> None:
    decision = decide_merge(
        head=HEAD,
        terms=[Term("review", True)],
        snapshot=PASS,
        pull_request=PULL,
        changed_paths=[PATH, "orchestra/example/schemas/example.json"],
        open_human_findings=[],
        config=_config(tmp_path, land),
        base_changed_paths=["docs/unrelated.md"],
        contract_deviations=["waiver"],
        visual_report_head=HEAD,
    )
    assert decision.decision == "wait-for-human"
    assert {reason.kind for reason in decision.reasons} == expected
    assert decision.event_payload("phase", "effort")["head"] == HEAD


@pytest.mark.parametrize("key", ["merge", "ui"])
def test_invalid_policy(tmp_path: Path, key: str) -> None:
    with pytest.raises(ProjectConfigError, match=rf"land\.{key}"):
        _config(tmp_path, f'{key} = "unexpected"')


def test_passing_evidence_allows_auto_merge(tmp_path: Path) -> None:
    decision = decide_merge(
        head=HEAD,
        terms=[Term("review", True)],
        snapshot=PASS,
        pull_request=PULL,
        changed_paths=[PATH],
        open_human_findings=[],
        config=_config(tmp_path, 'merge = "auto"\nui = "auto"'),
        trust_surface_paths=["base-policy/**"],
        base_changed_paths=["docs/unrelated.md"],
        contract_deviations=[],
        visual_report_head=HEAD,
    )
    assert decision.decision == "merge"
    assert decision.reasons == ()


@pytest.mark.parametrize(
    ("pull", "terms", "base_paths", "findings", "visual_head", "expected"),
    [
        (replace(PULL, head_sha=OTHER), (), (), (), HEAD, "head-mismatch"),
        (replace(PULL, state="CLOSED"), (), (), (), HEAD, "pull-request-closed"),
        (replace(PULL, is_draft=True), (), (), (), HEAD, "draft"),
        (replace(PULL, mergeable="CONFLICTING"), (), (), (), HEAD, "conflicts"),
        (replace(PULL, mergeable="UNKNOWN"), (), (), (), HEAD, "mergeability-unavailable"),
        (PULL, (Term("review", False),), (), (), HEAD, "phase-gate"),
        (PULL, (), (PATH,), (), HEAD, "base-overlap"),
        (PULL, (), (), ("finding-1",), HEAD, "human-findings"),
        (PULL, (), (), (), None, "visual-evidence"),
        (PULL, (), (), (), OTHER, "visual-evidence"),
    ],
)
def test_blocked_pr(
    tmp_path: Path,
    pull: GitHubPullRequestDetails,
    terms: tuple[Term, ...],
    base_paths: tuple[str, ...],
    findings: tuple[str, ...],
    visual_head: str | None,
    expected: str,
) -> None:
    decision = decide_merge(
        head=HEAD,
        terms=terms,
        snapshot=PASS,
        pull_request=pull,
        changed_paths=[PATH],
        open_human_findings=findings,
        config=_config(tmp_path, 'ui = "auto"'),
        base_changed_paths=base_paths,
        contract_deviations=[],
        visual_report_head=visual_head,
    )
    assert decision.decision == "blocked"
    assert [reason.kind for reason in decision.reasons] == [expected]
    assert not decision.pending_ci


def _check(state: CheckState, revision: str = HEAD) -> EvidenceSnapshot:
    return replace(PASS, results=(CheckEvidence(CHECK, state, revision),))


@pytest.mark.parametrize(
    ("snapshot", "expected"),
    [
        (EvidenceSnapshot(HEAD, unresolved="API unavailable"), "ci-unreadable"),
        (EvidenceSnapshot(HEAD), "ci-unreadable"),
        (replace(PASS, required_checks=(CHECK, CHECK)), "ci-unreadable"),
        (replace(PASS, results=()), "ci-missing"),
        (_check("missing"), "ci-missing"),
        (_check("pass", OTHER), "ci-stale"),
        (_check("fail"), "ci-failed"),
        (_check("pending"), "ci-pending"),
        (
            replace(PASS, head=OTHER, results=(CheckEvidence(CHECK, "pass", OTHER),)),
            "head-mismatch",
        ),
    ],
)
def test_blocked_ci(tmp_path: Path, snapshot: EvidenceSnapshot, expected: str) -> None:
    decision = decide_merge(
        head=HEAD,
        terms=[],
        snapshot=snapshot,
        pull_request=PULL,
        changed_paths=[],
        open_human_findings=[],
        config=_config(tmp_path, 'merge = "auto"'),
        base_changed_paths=[],
        contract_deviations=[],
    )
    assert decision.decision == "blocked"
    assert [reason.kind for reason in decision.reasons] == [expected]
    assert decision.pending_ci == (expected == "ci-pending")


def test_added_migration_entries() -> None:
    path = "orchestra/example/schemas/example.json"
    existing: JsonObject = {"from": "1", "to": "2"}
    before: JsonObject = {"migrations": [existing]}
    after: JsonObject = {"migrations": [existing, {"from": "2", "to": "3"}]}
    assert added_migrations({path: before}, {path: after}) == (f"{path} (2 → 3)",)


def test_requests_are_scoped_to_the_head(tmp_path: Path) -> None:
    directory = tmp_path / "deliver"
    assert read_merge_request(directory) is None
    assert not remove_merge_request(directory, HEAD)
    with pytest.raises(MergeRequestError, match="full commit SHA"):
        write_merge_request(directory, "abc")
    write_merge_request(directory, HEAD)
    assert read_merge_request(directory) == HEAD
    write_merge_request(directory, OTHER)
    assert not remove_merge_request(directory, HEAD)
    assert read_merge_request(directory) == OTHER
    assert remove_merge_request(directory, OTHER)
    assert read_merge_request(directory) is None


def test_actions_check_ids_match_the_pr_repository() -> None:
    check = CheckEvidence(
        CHECK, "fail", HEAD, "https://github.com/owner/repo/actions/runs/42/job/43"
    )
    assert actions_check_ids(check, PULL.url) == (42, 43)
    assert actions_check_ids(check, PULL.url.replace("/repo/", "/other/")) is None

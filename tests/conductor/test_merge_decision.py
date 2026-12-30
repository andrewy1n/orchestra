from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from orchestra.canon.types import JsonObject
from orchestra.conductor.landing.gate import Term
from orchestra.conductor.landing.github_evidence import actions_check_ids
from orchestra.conductor.landing.merge_decision import MergeDecision, added_migrations, decide_merge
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
from orchestra.config.project_config import ProjectConfig, ProjectConfigError, load_project_config
from orchestra.tools.github import GitHubPullRequestDetails

HEAD = "a" * 40
OTHER = "b" * 40
PATH = "ui/page.py"
CHECK = RequiredCheck("CI")
PULL = GitHubPullRequestDetails(
    42, "https://github.com/owner/repo/pull/42", "OPEN", False, HEAD, "main", OTHER, "MERGEABLE"
)
PASS = EvidenceSnapshot(HEAD, (CHECK,), (CheckEvidence(CHECK, "pass", HEAD),))


MILESTONE = "milestone/launch"
SCHEMA = "orchestra/example/schemas/example.json"
ALL_REASONS = {"trust-surface", "migration", "contract-deviation", "ui", "human-policy"}


def _config(
    tmp_path: Path,
    land: str,
    *,
    name: str = "config",
    scope: str = '["ui/**"]',
    trust: str = '["ui/**"]',
) -> ProjectConfig:
    root = tmp_path / name
    root.mkdir(exist_ok=True)
    (root / "orchestra.toml").write_text(
        f"""[verify.unit]
runner = ["pytest", "{{tests}}", "--junitxml={{report}}"]

[land]
{land}
[checks.capture]
kind = "dynamic"
command = "false"
scope = {scope}

[review.visual]
check = "capture"
output_dir = ".suite/capture"
dashboard_url = "http://localhost:8765"

[verification.trust_surface]
paths = {trust}
""",
        encoding="utf-8",
    )
    return load_project_config(root)


def _decide(
    tmp_path: Path,
    land: str,
    *,
    branch: str = "main",
    head_config: ProjectConfig | None = None,
    changed: Sequence[str] = (PATH, SCHEMA),
    deviations: Sequence[str] = ("waiver",),
    report: str | None = HEAD,
    base_config: ProjectConfig | None = None,
) -> MergeDecision:
    base = base_config or _config(tmp_path, land, name="base")
    return decide_merge(
        head=HEAD,
        terms=[Term("review", True)],
        snapshot=PASS,
        pull_request=replace(PULL, base_branch=branch),
        changed_paths=changed,
        open_human_findings=[],
        config=head_config or base,
        base_config=base,
        base_changed_paths=["docs/unrelated.md"],
        contract_deviations=deviations,
        visual_report_head=report,
    )


def _kinds(decision: MergeDecision) -> set[str]:
    return {reason.kind for reason in decision.reasons}


@pytest.mark.parametrize(
    ("land", "expected"),
    [
        ("", ALL_REASONS),
        ('merge = "auto"', ALL_REASONS - {"human-policy"}),
        ('ui = "auto"', ALL_REASONS - {"ui"}),
        ('merge = "auto"\nui = "auto"', {"trust-surface", "migration", "contract-deviation"}),
    ],
)
def test_human_reasons(tmp_path: Path, land: str, expected: set[str]) -> None:
    decision = _decide(tmp_path, land)
    assert decision.decision == "wait-for-human"
    assert _kinds(decision) == expected
    assert decision.event_payload("phase", "effort")["head"] == HEAD


@pytest.mark.parametrize("key", ["merge", "ui", "milestone"])
def test_invalid_policy(tmp_path: Path, key: str) -> None:
    with pytest.raises(ProjectConfigError, match=rf"land\.{key}"):
        _config(tmp_path, f'{key} = "unexpected"')


def test_passing_evidence_allows_auto_merge(tmp_path: Path) -> None:
    decision = _decide(
        tmp_path,
        'merge = "auto"\nui = "auto"',
        changed=[PATH],
        deviations=[],
        base_config=_config(
            tmp_path, 'merge = "auto"\nui = "auto"', name="base", trust='["base-policy/**"]'
        ),
    )
    assert decision.decision == "merge"
    assert decision.reasons == ()


@pytest.mark.parametrize(
    ("land", "expected"),
    [
        ("", ALL_REASONS),
        ('milestone = "human"', ALL_REASONS),
        ('milestone = "auto"', {"migration", "contract-deviation"}),
        ('merge = "auto"\nmilestone = "human"', ALL_REASONS - {"human-policy"}),
        ('merge = "auto"\nui = "auto"\nmilestone = "human"', ALL_REASONS - {"human-policy", "ui"}),
        ('merge = "auto"\nui = "auto"\nmilestone = "auto"', {"migration", "contract-deviation"}),
    ],
)
def test_milestone_policy_sets_the_reasons(tmp_path: Path, land: str, expected: set[str]) -> None:
    decision = _decide(tmp_path, land, branch=MILESTONE)
    assert decision.decision == "wait-for-human"
    assert _kinds(decision) == expected


def test_milestone_auto_merges_without_a_person(tmp_path: Path) -> None:
    decision = _decide(
        tmp_path, 'milestone = "auto"', branch=MILESTONE, changed=[PATH], deviations=[]
    )
    assert decision.decision == "merge"
    assert decision.reasons == ()


@pytest.mark.parametrize(
    "branch", ["main", "release/1.0", "milestones/launch", "phase/milestone/x"]
)
@pytest.mark.parametrize("land", ["", 'merge = "auto"', 'merge = "auto"\nui = "auto"'])
def test_milestone_policy_does_not_affect_other_bases(
    tmp_path: Path, branch: str, land: str
) -> None:
    plain = _decide(tmp_path, land, branch=branch)
    with_auto = _decide(tmp_path, f'{land}\nmilestone = "auto"', branch=branch)
    assert with_auto == plain
    assert _kinds(plain) >= {"trust-surface", "migration", "contract-deviation"}


def test_base_policy_overrides_the_head_policy(tmp_path: Path) -> None:
    loosened = _config(
        tmp_path,
        'merge = "auto"\nui = "auto"\nmilestone = "auto"',
        name="head",
        trust='["nothing/**"]',
    )
    decision = _decide(tmp_path, "", head_config=loosened, changed=[PATH], deviations=[])
    assert _kinds(decision) == {"trust-surface", "ui", "human-policy"}
    milestone = _decide(
        tmp_path, "", branch=MILESTONE, head_config=loosened, changed=[PATH], deviations=[]
    )
    assert _kinds(milestone) == {"trust-surface", "ui", "human-policy"}


def test_head_scope_without_a_report_blocks(tmp_path: Path) -> None:
    head = _config(tmp_path, 'ui = "auto"', name="head")
    base = _config(tmp_path, 'ui = "auto"', name="base", scope='["docs/**"]')
    decision = _decide(
        tmp_path, "", head_config=head, base_config=base, changed=[PATH], report=None
    )
    assert decision.decision == "blocked"
    assert [reason.kind for reason in decision.reasons] == ["visual-evidence"]


@pytest.mark.parametrize(
    "land",
    ['ui = "auto"\nmerge = "auto"', 'ui = "auto"\nmerge = "auto"\nmilestone = "auto"'],
)
def test_base_scope_without_a_report_waits_for_a_person(tmp_path: Path, land: str) -> None:
    head = _config(tmp_path, land, name="head", scope='["docs/**"]', trust='["docs/**"]')
    base = _config(tmp_path, land, name="base", trust='["docs/**"]')
    for branch in ("main", MILESTONE):
        decision = _decide(
            tmp_path,
            "",
            branch=branch,
            head_config=head,
            base_config=base,
            changed=[PATH],
            deviations=[],
            report=None,
        )
        assert decision.decision == "wait-for-human"
        assert _kinds(decision) == {"ui"}


def test_base_scope_with_a_report_follows_the_ui_policy(tmp_path: Path) -> None:
    head = _config(tmp_path, 'ui = "auto"\nmerge = "auto"', name="head", scope='["docs/**"]')
    base = _config(tmp_path, 'ui = "auto"\nmerge = "auto"', name="base", trust='["docs/**"]')
    decision = _decide(
        tmp_path, "", head_config=head, base_config=base, changed=[PATH], deviations=[]
    )
    assert decision.decision == "merge"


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
@pytest.mark.parametrize(
    "land_branch",
    [('ui = "auto"', "main"), ('ui = "auto"\nmilestone = "auto"', MILESTONE)],
)
def test_blocked_pr(
    tmp_path: Path,
    land_branch: tuple[str, str],
    pull: GitHubPullRequestDetails,
    terms: tuple[Term, ...],
    base_paths: tuple[str, ...],
    findings: tuple[str, ...],
    visual_head: str | None,
    expected: str,
) -> None:
    land, branch = land_branch
    config = _config(tmp_path, land)
    decision = decide_merge(
        head=HEAD,
        terms=terms,
        snapshot=PASS,
        pull_request=replace(pull, base_branch=branch),
        changed_paths=[PATH],
        open_human_findings=findings,
        config=config,
        base_config=config,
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
        base_config=_config(tmp_path, 'merge = "auto"', name="base"),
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


def _decide_with(tmp_path: Path, terms: Sequence[Term]) -> MergeDecision:
    base = _config(tmp_path, 'merge = "auto"\nui = "auto"', name="base", trust='["x/**"]')
    return decide_merge(
        head=HEAD,
        terms=terms,
        snapshot=PASS,
        pull_request=PULL,
        changed_paths=[PATH],
        open_human_findings=[],
        config=base,
        base_config=base,
        base_changed_paths=[],
        contract_deviations=[],
        visual_report_head=HEAD,
    )


def test_a_repair_that_needs_a_sign_off_blocks_the_merge_and_names_the_repair(
    tmp_path: Path,
) -> None:
    decision = _decide_with(
        tmp_path,
        [
            Term("repair-sign-off:slow-walk", False, "repair slow-walk needs a sign-off"),
            Term("repair-sign-off:signed", True),
        ],
    )

    assert decision.decision == "blocked"
    (reason,) = decision.reasons
    assert reason.kind == "repair-sign-off"
    assert "slow-walk" in reason.detail
    assert "signed" not in reason.detail


def test_a_missing_gate_term_is_still_a_phase_gate_reason(tmp_path: Path) -> None:
    decision = _decide_with(tmp_path, [Term("repair-proof:slow-walk", False, "no proof")])

    assert [reason.kind for reason in decision.reasons] == ["phase-gate"]


def test_a_valid_sign_off_leaves_the_merge_to_the_policy(tmp_path: Path) -> None:
    decision = _decide_with(tmp_path, [Term("repair-sign-off:slow-walk", True)])

    assert decision.decision == "merge"

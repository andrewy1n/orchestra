"""Evaluate one published head without reading or writing external state."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from orchestra.canon.schema import check_migrations
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.conductor.landing.gate import Term, format_missing, missing_terms
from orchestra.conductor.landing.landing import is_milestone_branch
from orchestra.conductor.landing.merge_evidence import (
    CIIssueKind,
    EvidenceSnapshot,
    ci_issues,
    evidence_problem,
)
from orchestra.conductor.verification.path_match import is_protected
from orchestra.conductor.verification.repair_proof import SIGN_OFF_TERM
from orchestra.config.project_config import ProjectConfig
from orchestra.tools.github import GitHubPullRequestDetails
from orchestra.tuner.catalog import paths_in_scope

DecisionKind = Literal["merge", "wait-for-human", "blocked"]
ReasonKind = (
    CIIssueKind
    | Literal[
        "head-mismatch",
        "pull-request-closed",
        "draft",
        "phase-gate",
        "repair-sign-off",
        "conflicts",
        "mergeability-unavailable",
        "base-overlap",
        "human-findings",
        "visual-evidence",
        "trust-surface",
        "migration",
        "contract-deviation",
        "ui",
        "human-policy",
    ]
)


@dataclass(frozen=True)
class MergeReason:
    kind: ReasonKind
    detail: str


@dataclass(frozen=True)
class MergeDecision:
    head: str
    decision: DecisionKind
    reasons: tuple[MergeReason, ...]
    mergeability_checked: bool

    @property
    def pending_ci(self) -> bool:
        return (
            self.decision == "blocked"
            and bool(self.reasons)
            and all(reason.kind == "ci-pending" for reason in self.reasons)
        )

    @property
    def awaiting_sign_off(self) -> bool:
        """True when only a missing repair sign-off blocks the merge, so a person must act."""
        return (
            self.decision == "blocked"
            and bool(self.reasons)
            and all(reason.kind == "repair-sign-off" for reason in self.reasons)
        )

    def event_payload(self, phase: str, effort: str) -> JsonObject:
        reasons: list[JsonValue] = [f"{reason.kind}: {reason.detail}" for reason in self.reasons]
        return {
            "phase": phase,
            "effort": effort,
            "head": self.head,
            "decision": self.decision,
            "reasons": reasons,
        }


def added_migrations(
    before: Mapping[str, JsonObject], after: Mapping[str, JsonObject]
) -> tuple[str, ...]:
    """Return migration entries added or modified in the supplied schema diff."""
    additions: list[str] = []
    for path, schema in sorted(after.items()):
        previous = check_migrations(before.get(path, {}).get("migrations", []), path)
        for step in check_migrations(schema.get("migrations", []), path):
            if step not in previous:
                additions.append(f"{path} ({step['from']} → {step['to']})")
    return tuple(additions)


def decide_merge(
    *,
    head: str,
    terms: Sequence[Term],
    snapshot: EvidenceSnapshot,
    pull_request: GitHubPullRequestDetails,
    changed_paths: Sequence[str],
    open_human_findings: Sequence[str],
    config: ProjectConfig,
    base_config: ProjectConfig,
    base_changed_paths: Sequence[str],
    contract_deviations: Sequence[str],
    migrations: Sequence[str] = (),
    visual_report_head: str | None = None,
) -> MergeDecision:
    """Evaluate HEAD. `config` is the head config. `base_config` sets the merge policy."""
    blocked: list[MergeReason] = []
    if not head or pull_request.head_sha != head or (snapshot.head and snapshot.head != head):
        blocked.append(MergeReason("head-mismatch", "evidence differs from the expected head"))
    if pull_request.state != "OPEN":
        blocked.append(MergeReason("pull-request-closed", "pull request is no longer open"))
    if pull_request.is_draft:
        blocked.append(MergeReason("draft", "pull request is a Draft"))
    if pull_request.mergeable == "CONFLICTING":
        blocked.append(MergeReason("conflicts", "pull request has merge conflicts"))
    elif pull_request.mergeable != "MERGEABLE":
        blocked.append(MergeReason("mergeability-unavailable", "mergeability is unavailable"))
    for term in missing_terms(terms):
        kind: ReasonKind = (
            "repair-sign-off" if term.name.startswith(SIGN_OFF_TERM) else "phase-gate"
        )
        blocked.append(MergeReason(kind, format_missing([term])[0]))
    blocked.extend(MergeReason("human-findings", finding) for finding in open_human_findings)
    blocked.extend(
        MergeReason("base-overlap", path)
        for path in sorted(set(base_changed_paths).intersection(changed_paths))
    )
    ui_head = _touches_visual_scope(config, changed_paths)
    ui_base = _touches_visual_scope(base_config, changed_paths)
    ui = ui_head or ui_base
    if visual_report_head is not None and visual_report_head != head:
        blocked.append(MergeReason("visual-evidence", "visual report belongs to another head"))
    elif ui_head and visual_report_head is None:
        blocked.append(MergeReason("visual-evidence", "visual report for this head is unavailable"))
    if (problem := evidence_problem(snapshot)) is not None:
        blocked.append(MergeReason("ci-unreadable", problem))
    else:
        blocked.extend(MergeReason(issue.kind, issue.detail) for issue in ci_issues(snapshot))
    if blocked:
        return MergeDecision(head, "blocked", tuple(blocked), True)

    milestone_auto = (
        is_milestone_branch(pull_request.base_branch) and base_config.milestone_policy == "auto"
    )
    reasons: list[MergeReason] = []
    if not milestone_auto:
        patterns = list(base_config.trust_surface_paths)
        reasons.extend(
            MergeReason("trust-surface", path)
            for path in sorted(set(changed_paths))
            if is_protected(path, patterns)
        )
    schema_paths = {
        path for path in changed_paths if is_protected(path, ["orchestra/*/schemas/**"])
    }
    reasons.extend(
        MergeReason("migration", path) for path in sorted(schema_paths.union(migrations))
    )
    reasons.extend(MergeReason("contract-deviation", detail) for detail in contract_deviations)
    unreported_base_scope = ui_base and not ui_head and visual_report_head is None
    if ui and (unreported_base_scope or (not milestone_auto and base_config.ui_policy == "human")):
        reasons.append(MergeReason("ui", "UI changes require human approval"))
    if not milestone_auto and base_config.merge_policy == "human":
        reasons.append(MergeReason("human-policy", "land.merge is human"))
    return MergeDecision(head, "wait-for-human" if reasons else "merge", tuple(reasons), True)


def _touches_visual_scope(config: ProjectConfig, changed_paths: Sequence[str]) -> bool:
    visual = config.review.visual
    return visual is not None and bool(
        paths_in_scope(config.checks[visual.check].scope, changed_paths)
    )

"""Read-only `orchestra view verification --phase <slug>` loader and renderers."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from orchestra.canon.project_config import (
    DIMENSIONS,
    Dimension,
    Disposition,
    load_project_config,
)
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.conductor.landing.landing import phase_place
from orchestra.conductor.verification.plan import (
    Obligation,
    VerificationPlan,
    resolve_verification_plan,
)
from orchestra.conductor.verification.review.trust_surface import trust_surface_patterns
from orchestra.score.planning.blueprint import current_blueprint
from orchestra.score.planning.effort import current_effort
from orchestra.score.planning.phase import current_phase_model
from orchestra.tools.errors import ToolError
from orchestra.tools.git import Git
from orchestra.tuner.evidence.quarantine import active_quarantines, utc_today
from orchestra.views.render import ViewError

_DISPOSITION_SECTIONS: tuple[tuple[Disposition, str], ...] = (
    ("block", "Block"),
    ("surface", "Surface"),
    ("advise", "Advisory"),
)


def _changed_paths(git: Git, effective_base: str, head: str) -> list[str]:
    result = git.run("diff", "--name-only", "--no-renames", "-z", f"{effective_base}..{head}")
    if result.returncode != 0:
        raise ViewError(f"git diff {effective_base}..{head} failed: {result.stderr.strip()}")
    return sorted({path for path in result.stdout.split("\0") if path})


def phase_verification_plan(
    records: Sequence[Record],
    root: Path,
    phase_slug: str,
    *,
    store_root: Path | None = None,
    base: str | None = None,
    head: str | None = None,
    kind: str | None = None,
) -> VerificationPlan:
    """Load pre-conditions read-only and derive the phase `VerificationPlan`."""
    phase = current_phase_model(phase_slug, records)
    if phase is None:
        raise ViewError(f"phase not found: {phase_slug}")
    blueprint = current_blueprint(records, phase_slug)
    effort = current_effort(records, phase.effort)
    resolved_kind = kind or (effort.kind if effort is not None else "deliver")
    place = phase_place(phase, root)
    repo = place.repo
    config_root = place.worktree if place.worktree.is_dir() else repo
    config = load_project_config(config_root)

    git = Git(repo)
    base_ref = base or place.base
    resolved_head = head or git.resolve(place.branch) or git.resolve("HEAD") or ""
    base_commit = git.resolve(base_ref)
    head_commit = git.resolve(resolved_head) if resolved_head else None
    effective_base = (
        git.merge_base(head_commit, base_commit)
        if (head_commit is not None and base_commit is not None)
        else (base_commit or base_ref)
    )
    changed = (
        _changed_paths(git, effective_base, head_commit)
        if (head_commit is not None and git.resolve(effective_base) is not None)
        else []
    )
    base_trust = (
        trust_surface_patterns(repo, effective_base)
        if git.resolve(effective_base) is not None
        else config.trust_surface_paths
    )
    store_dir = store_root or root
    quarantined: frozenset[str] = active_quarantines(records, utc_today(), store_dir)
    if quarantined:
        try:
            if git.common_dir() != Git(store_dir).common_dir():
                quarantined = frozenset[str]()
        except ToolError:
            quarantined = frozenset[str]()
    return resolve_verification_plan(
        config=config,
        records=records,
        phase=phase,
        blueprint=blueprint,
        changed_paths=changed,
        head=head_commit or "",
        base=base_ref,
        scope="phase",
        kind=resolved_kind,
        base_trust_paths=base_trust,
        quarantined=quarantined,
    )


def _obligation_json(ob: Obligation) -> JsonObject:
    return {
        "id": ob.id,
        "title": ob.title,
        "dimension": ob.dimension,
        "fidelity": ob.fidelity,
        "scope": ob.scope,
        "disposition": ob.disposition,
        "source": ob.source,
        "verifiers": list(ob.verifiers),
        "status": ob.status,
        "evidence_ids": list(ob.evidence_ids),
        "detail": ob.detail,
    }


def verification_plan_payload(plan: VerificationPlan) -> JsonObject:
    """Serialize a derived `VerificationPlan` into a JSON-compatible mapping."""
    items: list[JsonValue] = [_obligation_json(ob) for ob in plan.obligations]
    return {
        "phase": plan.phase,
        "domain": plan.domain,
        "kind": plan.kind,
        "head": plan.head,
        "base": plan.base,
        "changed_paths": list(plan.changed_paths),
        "trust_surface_hits": list(plan.trust_surface_hits),
        "summary": {
            "total": len(plan.obligations),
            "block": len(plan.blocking),
            "surface": len(plan.surfaced),
            "advise": len(plan.advisory),
            "unbacked": len(plan.unbacked),
        },
        "obligations": items,
    }


def _dimension_groups(
    obligations: Sequence[Obligation],
) -> list[tuple[Dimension, list[Obligation]]]:
    grouped: dict[Dimension, list[Obligation]] = {}
    for ob in obligations:
        grouped.setdefault(ob.dimension, []).append(ob)
    return [(dimension, grouped[dimension]) for dimension in DIMENSIONS if dimension in grouped]


def _format_obligation(ob: Obligation) -> str:
    verifiers = ", ".join(ob.verifiers) if ob.verifiers else "none"
    fidelity = ob.fidelity or "none"
    line = (
        f"- [{ob.status}] `{ob.id}` — {ob.title} "
        f"(source: `{ob.source}`, fidelity: `{fidelity}`, verifiers: `{verifiers}`)"
    )
    if ob.detail:
        return f"{line}\n  - {ob.detail}"
    return line


def render_verification_plan(plan: VerificationPlan) -> str:
    """Render a `VerificationPlan` grouped by disposition and dimension."""
    lines = [
        f"# Verification Plan: {plan.phase}",
        "",
        f"Domain: `{plan.domain}` | Kind: `{plan.kind}` | "
        f"Base: `{plan.base}` | Head: `{plan.head or 'none'}`",
    ]
    if plan.trust_surface_hits:
        hits = ", ".join(f"`{path}`" for path in plan.trust_surface_hits)
        lines.append(f"Trust-surface edits: {hits}")
    for disposition, heading in _DISPOSITION_SECTIONS:
        lines.extend(["", f"## {heading}"])
        matching = [ob for ob in plan.obligations if ob.disposition == disposition]
        if not matching:
            lines.extend(["", "none"])
            continue
        for dimension, items in _dimension_groups(matching):
            lines.extend(["", f"### {dimension}", ""])
            lines.extend(_format_obligation(item) for item in items)
    return "\n".join(lines)

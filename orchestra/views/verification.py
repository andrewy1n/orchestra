"""Read-only `orchestra view verification --phase <slug>` loader and renderers."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.conductor.landing.landing import LandingPlaceError, phase_place
from orchestra.conductor.verification.phase_diff import Unavailable
from orchestra.conductor.verification.phase_plan import load_phase_plan, phase_quarantines
from orchestra.conductor.verification.plan import Obligation, VerificationPlan
from orchestra.config.project_config import (
    DIMENSIONS,
    Dimension,
    Disposition,
    load_project_config_at_revision,
)
from orchestra.score.planning.phase import current_phase_model
from orchestra.tools.git import Git
from orchestra.views.render import ViewError

_DISPOSITION_SECTIONS: tuple[tuple[Disposition, str], ...] = (
    ("block", "Block"),
    ("surface", "Surface"),
    ("advise", "Advisory"),
)


def phase_verification_plan(
    records: Sequence[Record],
    root: Path,
    phase_slug: str,
    *,
    store_root: Path | None = None,
) -> VerificationPlan:
    """Load pre-conditions read-only and derive the phase `VerificationPlan`."""
    phase = current_phase_model(phase_slug, records)
    if phase is None:
        raise ViewError(f"phase not found: {phase_slug}")
    try:
        place = phase_place(phase, root)
    except LandingPlaceError as error:
        raise ViewError(str(error)) from error
    head = Git(place.repo).resolve(place.branch)
    if head is None:
        raise ViewError(f"phase branch {place.branch!r} does not resolve in {place.repo}")
    plan = load_phase_plan(
        records,
        phase,
        repo=place.repo,
        base=place.base,
        head=head,
        config=load_project_config_at_revision(place.repo, head),
        quarantined=phase_quarantines(records, place.repo, store_root or root),
    )
    if isinstance(plan, Unavailable):
        raise ViewError(plan.reason)
    return plan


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
        f"Domain: `{plan.domain or 'none (no blueprint)'}` | Kind: `{plan.kind}` | "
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

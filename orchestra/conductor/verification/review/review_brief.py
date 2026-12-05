"""Build the phase-end reviewer brief from the store and the phase diff."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from orchestra.canon.check_run import read_check_run, readable_records
from orchestra.canon.errors import StoreError
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.verification.review import protected_paths, repeat_review, reviewer
from orchestra.conductor.verification.review.repair_brief import (
    ArchitectureContext,
    read_pinned_constraints,
)
from orchestra.score.lookups import current_phase, readable_acceptances
from orchestra.score.planning.artifacts import (
    load_verified_blueprint_artifacts,
    render_pinned_artifacts,
)
from orchestra.score.planning.blueprint import Blueprint, current_blueprint
from orchestra.score.planning.standing_constraint import render_standing_constraint
from orchestra.score.planning.work_item import readable_work_items
from orchestra.score.workflow.workflow_reviews import protected_paths_approval
from orchestra.tools import Git

ArchitectureReview = Callable[[Sequence[Record], Path, str, str, str], str]

_BLUEPRINT_NOTE = (
    "Inputs are limited to the Locked Contract, pinned artifacts, standing constraints, "
    "architecture boundaries, the phase diff, and prior reviewer findings on repeat reviews. "
    "Implementation Plan, execution reports, check-runs, assessments, and repair passes are excluded."
)


def load_review_records(project: Project) -> list[Record]:
    records: list[Record] = []
    failures: list[str] = []
    for kind in sorted(reviewer.ALLOWED_KINDS):
        record_type = f"score:{kind}"
        try:
            rows = project.list(record_type)
        except StoreError as exc:
            failures.append(f"{record_type}: {exc}")
            continue
        records.extend(row for row in rows if isinstance(row, dict))  # pyright: ignore[reportUnnecessaryIsInstance]
    if failures:
        raise RuntimeError("; ".join(failures))
    return readable_acceptances(readable_work_items(records))


def build_review_brief(
    project: Project,
    work: Path,
    *,
    base: str,
    phase_head: str,
    phase: str | None,
    architecture_review: ArchitectureReview,
    architecture_context: ArchitectureContext,
) -> str:
    if phase is not None:
        records = project.records()
        blueprint = current_blueprint(records, phase)
        if blueprint is not None:
            return _blueprint_review_brief(
                project,
                work,
                records,
                blueprint,
                base=base,
                phase_head=phase_head,
                phase=phase,
                architecture_review=architecture_review,
                architecture_context=architecture_context,
            )
    records = load_review_records(project)
    phase_diff = reviewer.git_phase_diff(work, base=base, phase_head=phase_head)
    brief = reviewer.build_reviewer_brief(
        records=records,
        phase_diff=phase_diff,
        base=base,
        phase_head=phase_head,
        phase=phase,
    )
    protected = protected_paths.changed_protected_paths(work, base=base, phase_head=phase_head)
    if protected:
        declared = protected_paths.declared_paths(_phase_body(project, phase))
        approval = protected_paths_approval(project.records(), phase).state if phase else "missing"
        section = protected_paths.protected_paths_section(protected, declared, approval)
        brief = f"{brief.rstrip()}\n\n{section}"
    if phase is None:
        return brief
    stored = readable_acceptances(readable_work_items(readable_records(project.records())))
    architecture = architecture_review(stored, work, phase, base, phase_head)
    if architecture:
        brief = f"{brief.rstrip()}\n\n{architecture}"
    prior = repeat_review.prior_failed_review(project, phase)
    if prior is None:
        return brief
    repeat = _repeat_sections(work, prior, phase_head=phase_head)
    return f"{brief.rstrip()}\n\n{repeat}"


def _blueprint_review_brief(
    project: Project,
    work: Path,
    records: Sequence[Record],
    blueprint: Blueprint,
    *,
    base: str,
    phase_head: str,
    phase: str,
    architecture_review: ArchitectureReview,
    architecture_context: ArchitectureContext,
) -> str:
    blocks = [
        "\n".join(["# Reviewer brief", "", _BLUEPRINT_NOTE]),
        "\n".join(
            [
                "## Locked Contract",
                "",
                (
                    f"**phase**: {blueprint.phase}; **domain**: {blueprint.domain}; "
                    f"**contract_sha256**: `{blueprint.contract_sha256}`"
                ),
                "",
                blueprint.contract.strip(),
            ]
        ),
    ]
    verified_artifacts = load_verified_blueprint_artifacts(work, blueprint)
    rendered_artifacts = render_pinned_artifacts(verified_artifacts)
    if rendered_artifacts:
        blocks.append(f"## Pinned Artifacts\n\n{rendered_artifacts}")
    if blueprint.standing_constraints:
        constraints = read_pinned_constraints(records, blueprint.standing_constraints)
        rendered = "\n\n".join(render_standing_constraint(item) for item in constraints)
        blocks.append(f"## Standing Constraints\n\n{rendered}")
    context, _ = architecture_context(records, _changed_paths(work, base, phase_head))
    context = context.strip()
    if context:
        blocks.append(f"## Architecture Context\n\n{context}")
    # score:blueprint.protected_paths is wired into the gate in Phase 52; Phase 51 enforces the approved phase-body ## Protected paths declaration.
    protected = protected_paths.changed_protected_paths(work, base=base, phase_head=phase_head)
    if protected:
        declared = protected_paths.declared_paths(_phase_body(project, phase))
        approval = protected_paths_approval(records, phase).state
        blocks.append(
            protected_paths.protected_paths_section(protected, declared, approval).rstrip("\n")
        )
    diff_label = reviewer.phase_diff_range(base, phase_head)
    phase_diff = reviewer.git_phase_diff(work, base=base, phase_head=phase_head)
    blocks.append(
        "\n".join(
            [
                "## Phase diff",
                "",
                f"`git diff {diff_label}`",
                "",
                "```diff",
                phase_diff.rstrip() if phase_diff else "(empty)",
                "```",
            ]
        )
    )
    architecture = architecture_review(records, work, phase, base, phase_head)
    if architecture:
        blocks.append(architecture.rstrip("\n"))
    prior = repeat_review.prior_failed_review(project, phase)
    if prior is not None:
        blocks.append(_repeat_sections(work, prior, phase_head=phase_head).rstrip("\n"))
    return "\n\n".join(blocks) + "\n"


def _changed_paths(work: Path, base: str, phase_head: str) -> list[str]:
    result = Git(work).run("diff", "--name-only", f"{base}..{phase_head}")
    if result.returncode != 0:
        raise RuntimeError(
            f"cannot list changed paths {base}..{phase_head}: {result.stderr.strip()}"
        )
    return [line for line in result.stdout.splitlines() if line]


def _phase_body(project: Project, phase: str | None) -> str:
    if phase is None:
        return ""
    record = current_phase(phase, project.records())
    return str(record.get("body") or "") if record is not None else ""


def _repeat_sections(work: Path, prior: Record, *, phase_head: str) -> str:
    reviewed = read_check_run(prior).revision
    git = Git(work)
    repair = git.run("diff", f"{reviewed}..{phase_head}")
    names = git.run("diff", "--name-only", "--no-renames", f"{reviewed}..{phase_head}")
    for result in (repair, names):
        if result.returncode != 0:
            raise RuntimeError(
                f"cannot read the repair diff {reviewed}..{phase_head}: {result.stderr.strip()}"
            )
    repair_diff = repair.stdout
    changed = [line for line in names.stdout.splitlines() if line]
    findings = str(prior.get("body") or "").strip()
    callers = repeat_review.affected_callers(work, changed)
    lines = ["## Prior review", "", f"Reviewed revision: `{reviewed}`", ""]
    lines += [findings, ""] if findings else []
    lines += ["## Repair diff", "", f"`git diff {reviewed}..{phase_head}`", ""]
    lines += ["```diff", repair_diff.rstrip() or "(empty)", "```", ""]
    lines += ["## Affected callers", ""]
    lines += [f"- {path}" for path in callers] or ["(none)"]
    lines.append("")
    unscanned = repeat_review.unscanned_files(work)
    if unscanned:
        lines += ["## Unscanned files", "", "These Python files could not be read or parsed:", ""]
        lines += [f"- {path}" for path in unscanned]
        lines.append("")
    if repeat_review.needs_expansion(work, changed):
        lines += [
            "## Expanded review",
            "",
            "The repair touches a shared contract, a permission boundary, or integration "
            "behavior. Review the affected callers and the changed contract beyond the "
            "prior findings.",
            "",
        ]
    return "\n".join(lines)

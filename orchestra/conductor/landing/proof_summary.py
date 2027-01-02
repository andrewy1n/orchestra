"""Derive a structured proof summary from records, the verification plan, and the diff."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from orchestra.canon.types import Record
from orchestra.conductor.verification.check_run_detail import (
    blocking_meta_gaps,
    obligation_detail_lines,
)
from orchestra.conductor.verification.evidence.head_evidence import (
    EvidenceIndex,
    check_at_head,
    latest_review,
    review_at_head,
)
from orchestra.conductor.verification.evidence.revision import revision_matches
from orchestra.conductor.verification.phase_diff import Unavailable
from orchestra.conductor.verification.phase_plan import load_phase_plan, phase_quarantines
from orchestra.conductor.verification.plan import Obligation, VerificationPlan
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.conductor.verification.review.reviewer import (
    ParsedReviewerOutput,
    ReviewerFinding,
    parse_recorded_review,
)
from orchestra.config.project_config import load_project_config
from orchestra.score.planning.phase import Phase, read_phase
from orchestra.tools import Git
from orchestra.tools.errors import ToolError

AttentionTone = Literal["warn", "bad"]
_AREA_LIMIT = 6
_FILE_LIMIT = 8
_DIFF_LINE_LIMIT = 20
_SENTENCE = re.compile(r".+?(?:(?<=[.!?])(?=\s|$)|(?=\n)|$)")
_CHURN = "meta-test-churn"


@dataclass(frozen=True)
class AttentionItem:
    tag: str
    tone: AttentionTone
    summary: str
    details: tuple[str, ...] = ()


@dataclass(frozen=True)
class ChangeArea:
    name: str
    summary: str
    files: tuple[str, ...]


@dataclass(frozen=True)
class AuditReceipt:
    name: str
    dimension: str
    status: str
    record_id: str


@dataclass(frozen=True)
class ProofAudit:
    passed: int
    total: int
    head: str
    base: str
    review_verdict: str | None
    receipts: tuple[AuditReceipt, ...]


@dataclass(frozen=True)
class ProofSummary:
    attention: tuple[AttentionItem, ...]
    change_map: tuple[ChangeArea, ...]
    audit: ProofAudit


def proof_summary(
    records: Sequence[Record],
    phase: Phase | Record,
    *,
    worktree: Path | None,
    head: str,
    base: str,
    changed_paths: Sequence[str] | None = None,
    deviations: Sequence[str] = (),
    store: Path | None = None,
) -> ProofSummary:
    """Map plan, review, and path evidence to attention, change_map, and audit."""
    model = phase if isinstance(phase, Phase) else read_phase(phase)
    repo = _readable_worktree(worktree)
    paths = tuple(changed_paths) if changed_paths is not None else ()
    try:
        return _build(
            records,
            model,
            worktree=repo,
            head=head,
            base=base,
            changed_paths=paths if changed_paths is not None else None,
            deviations=deviations,
            store=store,
        )
    except (OSError, ToolError, ValueError):
        try:
            audit = _records_audit(records, model, head, base, store or repo)
        except (OSError, ToolError, ValueError):
            audit = ProofAudit(0, 0, head, base, None, ())
        return ProofSummary(
            attention=(_notice("Verification plan unavailable"),),
            change_map=_change_map(paths, ""),
            audit=audit,
        )


def _build(
    records: Sequence[Record],
    phase: Phase,
    *,
    worktree: Path | None,
    head: str,
    base: str,
    changed_paths: tuple[str, ...] | None,
    deviations: Sequence[str],
    store: Path | None,
) -> ProofSummary:
    index = EvidenceIndex(records)
    parsed, review_notice = _review(index, phase)
    plan, plan_notice, plan_paths = _plan(records, phase, worktree, head, base, store)
    paths = changed_paths if changed_paths is not None else plan_paths
    paths_notice = ""
    if not paths and worktree is not None:
        paths, paths_notice = _git_paths(worktree, base, head)
    interfaces = ""
    if parsed is not None:
        interfaces = parsed["integration"].get("interfaces", "")
    attention = _attention(
        records,
        phase,
        index,
        plan,
        parsed,
        worktree=worktree,
        head=head,
        base=base,
        deviations=deviations,
        notices=tuple(item for item in (plan_notice, review_notice, paths_notice) if item),
    )
    audit = (
        _plan_audit(plan, head, base, parsed)
        if plan is not None
        else _records_audit(records, phase, head, base, store or worktree)
    )
    return ProofSummary(attention, _change_map(paths, interfaces), audit)


def _readable_worktree(worktree: Path | None) -> Path | None:
    if worktree is None:
        return None
    try:
        return worktree if worktree.is_dir() else None
    # nosemgrep: orchestra.fail-loud-except -- None makes the plan notice report the missing worktree
    except OSError:
        return None


def _plan(
    records: Sequence[Record],
    phase: Phase,
    worktree: Path | None,
    head: str,
    base: str,
    store: Path | None,
) -> tuple[VerificationPlan | None, str, tuple[str, ...]]:
    if worktree is None:
        return None, "Verification plan unavailable: worktree is missing", ()
    try:
        config = load_project_config(worktree)
        loaded = load_phase_plan(
            records,
            phase,
            repo=worktree,
            base=base,
            head=head,
            config=config,
            quarantined=phase_quarantines(records, worktree, store or worktree),
        )
    except (OSError, ToolError, ValueError) as error:
        return None, f"Verification plan unavailable: {error}", ()
    if isinstance(loaded, Unavailable):
        return None, f"Verification plan unavailable: {loaded.reason}", ()
    return loaded, "", loaded.changed_paths


def _review(index: EvidenceIndex, phase: Phase) -> tuple[ParsedReviewerOutput | None, str]:
    record = latest_review(index, phase.subject, phase.effort)
    if record is None:
        return None, ""
    try:
        parsed = parse_recorded_review(record.get("body") or "")
    except (OSError, ToolError, ValueError):
        return None, f"Reviewer notes unavailable: {record['id']} holds no reviewer output"
    if parsed["verdict"] not in ("PASS", "NEEDS_WORK"):
        return None, f"Reviewer notes unavailable: {record['id']} holds no reviewer output"
    return parsed, ""


def _attention(
    records: Sequence[Record],
    phase: Phase,
    index: EvidenceIndex,
    plan: VerificationPlan | None,
    parsed: ParsedReviewerOutput | None,
    *,
    worktree: Path | None,
    head: str,
    base: str,
    deviations: Sequence[str],
    notices: Sequence[str],
) -> tuple[AttentionItem, ...]:
    items: list[AttentionItem] = []
    items.extend(_notice(text) for text in notices)
    deviation_texts = _deviation_texts(records, phase, deviations)
    if deviation_texts:
        items.append(
            AttentionItem(
                "Deviation",
                "warn",
                f"{len(deviation_texts)} contract deviation(s)",
                deviation_texts,
            )
        )
    if plan is not None:
        items.extend(_plan_attention(index, plan, worktree, head, base))
    if parsed is not None:
        items.extend(_judgment_items(parsed["findings"]))
    return tuple(items)


def _plan_attention(
    index: EvidenceIndex,
    plan: VerificationPlan,
    worktree: Path | None,
    head: str,
    base: str,
) -> list[AttentionItem]:
    items: list[AttentionItem] = []
    churn = _churn_obligation(plan)
    if churn is not None:
        details = obligation_detail_lines(index, churn) or ((churn.detail,) if churn.detail else ())
        items.append(AttentionItem("Test churn", "warn", f"`{churn.id}` {churn.status}", details))
    if plan.trust_surface_hits:
        details = list(plan.trust_surface_hits)
        details.extend(_trust_diff(worktree, base, head, plan.trust_surface_hits))
        items.append(
            AttentionItem(
                "Trust surface",
                "warn",
                "Trust surface modified: " + ", ".join(plan.trust_surface_hits),
                tuple(details),
            )
        )
    if plan.unbacked:
        items.append(
            AttentionItem(
                "Unbacked",
                "warn",
                f"{len(plan.unbacked)} unbacked obligation(s)",
                tuple(
                    f"`{ob.id}` — {ob.detail}" if ob.detail else f"`{ob.id}`"
                    for ob in plan.unbacked
                ),
            )
        )
    blocking = tuple(ob for ob in blocking_meta_gaps(plan) if not _is_churn(ob))
    if blocking:
        items.append(_meta_item(index, blocking, "bad", "Blocking meta-verification gap"))
    surfaced = tuple(
        ob
        for ob in plan.surfaced
        if ob.source != "trust-surface"
        and ob.status not in ("passed", "unbacked")
        and not _is_churn(ob)
        and ob not in blocking
    )
    if surfaced:
        items.append(_meta_item(index, surfaced, "warn", "Surfaced verification gap"))
    return items


def _meta_item(
    index: EvidenceIndex,
    obligations: Sequence[Obligation],
    tone: AttentionTone,
    summary: str,
) -> AttentionItem:
    details: list[str] = []
    for ob in obligations:
        details.append(f"`{ob.id}` {ob.status}" + (f" — {ob.detail}" if ob.detail else ""))
        details.extend(obligation_detail_lines(index, ob))
    return AttentionItem("Meta gap", tone, summary, tuple(details))


def _judgment_items(findings: Sequence[ReviewerFinding]) -> list[AttentionItem]:
    items: list[AttentionItem] = []
    for finding in findings:
        if finding["severity"] != "judgment" or finding.get("blocking"):
            continue
        details = [finding["observed"], *finding.get("locations", ())]
        items.append(
            AttentionItem(
                "Judgment",
                "warn",
                f"{finding['task']} {finding['kind']}: {finding['observed']}",
                tuple(item for item in details if item),
            )
        )
    return items


def _deviation_texts(
    records: Sequence[Record], phase: Phase, deviations: Sequence[str]
) -> tuple[str, ...]:
    texts = [item.strip() for item in deviations if item.strip()]
    try:
        for repair in phase_repair_passes(records, phase.subject):
            if repair.outcome == "contract-contradiction":
                texts.append(f"Round {repair.round} contract contradiction: {repair.summary}")
    except (OSError, ToolError, ValueError):
        return tuple(dict.fromkeys(texts))
    return tuple(dict.fromkeys(texts))


def _churn_obligation(plan: VerificationPlan) -> Obligation | None:
    for ob in plan.obligations:
        if _is_churn(ob) and ob.status != "passed":
            return ob
    return None


def _is_churn(ob: Obligation) -> bool:
    return _CHURN in ob.verifiers or ob.id == f"check:{_CHURN}" or ob.title == _CHURN


def _trust_diff(
    worktree: Path | None, base: str, head: str, paths: Sequence[str]
) -> tuple[str, ...]:
    if worktree is None or not paths:
        return ()
    try:
        result = Git(worktree).run("diff", "--unified=0", f"{base}..{head}", "--", *paths)
    except (OSError, ToolError, ValueError) as error:
        return (f"diff unavailable: {error}",)
    if result.returncode != 0:
        return (f"diff unavailable: {result.stderr.strip()}",)
    lines = [line for line in result.stdout.splitlines() if line]
    return tuple(lines[:_DIFF_LINE_LIMIT])


def _git_paths(worktree: Path, base: str, head: str) -> tuple[tuple[str, ...], str]:
    try:
        return Git(worktree).changed_paths(base, head), ""
    except (OSError, ToolError, ValueError) as error:
        return (), f"Changed paths unavailable: {error}"


def _change_map(paths: Sequence[str], interfaces: str) -> tuple[ChangeArea, ...]:
    grouped: dict[str, list[str]] = {}
    for path in paths:
        grouped.setdefault(_area_name(path), []).append(path)
    names = sorted(grouped)
    if len(names) > _AREA_LIMIT:
        kept = names[: _AREA_LIMIT - 1]
        overflow = [path for name in names[_AREA_LIMIT - 1 :] for path in grouped[name]]
        grouped = {name: grouped[name] for name in kept}
        grouped["other"] = overflow
        names = [*kept, "other"]
    sentences = _sentences(interfaces)
    areas: list[ChangeArea] = []
    for name in names:
        files = tuple(sorted(dict.fromkeys(grouped[name])))
        shown = files[:_FILE_LIMIT]
        extra = len(files) - len(shown)
        listed = (*shown, f"+{extra} more") if extra else shown
        matched = tuple(sentence for sentence in sentences if _sentence_matches(sentence, files))
        summary = " ".join(matched) if matched else _count_summary(name, len(files))
        areas.append(ChangeArea(name, summary, listed))
    return tuple(areas)


def _area_name(path: str) -> str:
    parts = PurePosixPath(path).parts
    if len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    return parts[0] if parts else path


def _sentences(text: str) -> tuple[str, ...]:
    return tuple(
        match.group(0).strip() for match in _SENTENCE.finditer(text) if match.group(0).strip()
    )


def _sentence_matches(sentence: str, files: Sequence[str]) -> bool:
    lowered = sentence.lower()
    for path in files:
        posix = PurePosixPath(path)
        tokens = {
            posix.name.lower(),
            posix.stem.lower(),
            path.lower(),
            path.replace("/", ".").lower(),
        }
        if posix.suffix:
            tokens.add(path[: -len(posix.suffix)].replace("/", ".").lower())
        if any(token and token in lowered for token in tokens):
            return True
    return False


def _count_summary(name: str, count: int) -> str:
    noun = "file" if count == 1 else "files"
    return f"{count} {noun} changed in {name}"


def _plan_audit(
    plan: VerificationPlan,
    head: str,
    base: str,
    parsed: ParsedReviewerOutput | None,
) -> ProofAudit:
    receipts = tuple(
        AuditReceipt(
            ob.title or ob.id,
            ob.dimension,
            ob.status,
            ob.evidence_ids[0] if ob.evidence_ids else "",
        )
        for ob in plan.obligations
        if ob.source == "catalog"
    )
    passed = sum(1 for receipt in receipts if receipt.status == "passed")
    verdict = parsed["verdict"] if parsed is not None else None
    return ProofAudit(passed, len(receipts), head, base, verdict, receipts)


def _records_audit(
    records: Sequence[Record],
    phase: Phase,
    head: str,
    base: str,
    root: Path | None,
) -> ProofAudit:
    index = EvidenceIndex(records)
    parsed, _ = _review(index, phase)
    receipts = _record_receipts(index, phase, head, root)
    passed = sum(1 for receipt in receipts if receipt.status in ("pass", "passed"))
    verdict = parsed["verdict"] if parsed is not None else None
    return ProofAudit(passed, len(receipts), head, base, verdict, receipts)


def _record_receipts(
    index: EvidenceIndex, phase: Phase, head: str, root: Path | None
) -> tuple[AuditReceipt, ...]:
    checks = _configured_checks(root)
    if checks:
        receipts: list[AuditReceipt] = []
        for check_id, dimension, kind in checks:
            if kind == "review":
                answer = review_at_head(index, phase.subject, phase.effort, head or None)
            else:
                answer = check_at_head(index, check_id, f"{phase.subject}-{check_id}", head)
            run = answer.run
            status = "passed" if answer.holds else ("not-run" if run is None else "failed")
            receipts.append(
                AuditReceipt(check_id, dimension, status, run["id"] if run is not None else "")
            )
        return tuple(receipts)
    latest: dict[str, Record] = {}
    for record in index.check_runs:
        run = index.check_run(record)
        if run.effort != phase.effort:
            continue
        if head and not revision_matches(run.revision, head):
            continue
        latest[run.check_name] = record
    return tuple(
        AuditReceipt(
            index.check_run(record).check_name,
            "",
            index.check_run(record).result,
            record["id"],
        )
        for record in latest.values()
    )


def _configured_checks(root: Path | None) -> tuple[tuple[str, str, str], ...]:
    if root is None:
        return ()
    try:
        config = load_project_config(root)
    # nosemgrep: orchestra.fail-loud-except -- the plan notice reports the config; list recorded check-runs
    except (OSError, ToolError, ValueError):
        return ()
    return tuple((check.id, check.dimension, check.kind) for check in config.checks.values())


def _notice(text: str) -> AttentionItem:
    return AttentionItem("Notice", "warn", text, (text,))

"""Head evidence rules for Conductor check-runs.

One implementation of ownership, correction, latest-order and revision rules
for the acceptance, review and suite questions a caller asks of a phase head.
The module reads no store, Git state or file. Callers pass the records and
select the head.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from heapq import merge

from orchestra.canon import record_payload
from orchestra.canon.check_run import CHECK_RUN_TYPE, CheckRun, read_check_run
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.types import Record
from orchestra.conductor.verification.evidence.acceptance_amendment import COMMAND_AMENDMENT_KEY
from orchestra.conductor.verification.evidence.revision import revision_matches
from orchestra.score.lookups import (
    cached_object,
    check_run_criteria,
    direct_corrected_ids,
    record_order,
    same_prepared_source,
)

RUNNER = "orchestra"
SUITE_EVIDENCE_KIND = "integration"
SUITE_SUBJECT_SUFFIX = "-suite"
REVIEW_METHOD = "review"
REVIEW_SUBJECT_SUFFIX = "-review"


@dataclass(frozen=True)
class Answer:
    holds: bool
    run: Record | None = None
    reason: str = ""


@dataclass
class _EvidenceParts:
    check_runs: list[Record]
    typed: dict[str, CheckRun]
    amended_commands: set[str]
    by_criterion: dict[str, list[tuple[int, Record]]]
    reviews: dict[tuple[str, str], list[Record]]


def _run_names(record: Record, criterion_id: object) -> set[str]:
    names = {record["subject"]}
    if isinstance(criterion_id, str):
        names.add(criterion_id)
    return names


def _review_names(run: CheckRun) -> set[str]:
    return _run_names(run.record, run.criterion_id) if run.method == REVIEW_METHOD else set()


def phase_review_runs(records: Sequence[Record], phase_slug: str) -> list[CheckRun]:
    """Read phase reviews across efforts without parsing unrelated check-runs."""
    subject = phase_slug + REVIEW_SUBJECT_SUFFIX
    stored = [record for record in records if record["record_type"] == CHECK_RUN_TYPE]
    corrected = {
        target
        for record in stored
        for target in (record.get("relationships") or {}).get("corrects") or []
    }
    runs: list[CheckRun] = []
    for record in stored:
        criterion_id = record_payload(record).get("criterion_id")
        if subject not in _run_names(record, criterion_id):
            continue
        try:
            run = read_check_run(record)
        except RecordShapeError:
            if record["id"] not in corrected:
                raise
            continue
        if subject in _review_names(run):
            runs.append(run)
    return runs


def _evidence_parts(records: Sequence[Record]) -> _EvidenceParts:
    corrected = direct_corrected_ids(records)
    check_runs: list[Record] = []
    typed: dict[str, CheckRun] = {}
    by_criterion: dict[str, list[tuple[int, Record]]] = {}
    amended: set[str] = set()
    reviews: dict[tuple[str, str], list[Record]] = {}
    for record in records:
        if record["record_type"] == CHECK_RUN_TYPE:
            if record["id"] in corrected:
                continue
            run = typed[record["id"]] = read_check_run(record)
            position = len(check_runs)
            check_runs.append(record)
            by_criterion.setdefault(run.criterion_id, []).append((position, record))
            for name in _review_names(run):
                reviews.setdefault((run.effort, name), []).append(record)
            continue
        if record["record_type"] != "conductor:assignment-amendment":
            continue
        provenance = record.get("provenance")
        if isinstance(provenance, dict) and isinstance(
            acceptance_id := provenance.get(COMMAND_AMENDMENT_KEY), str
        ):
            amended.add(acceptance_id)
    return _EvidenceParts(check_runs, typed, amended, by_criterion, reviews)


class EvidenceIndex:
    """Check-run lookups for one unchanged record snapshot."""

    def __init__(self, records: Sequence[Record]) -> None:
        if same_prepared_source(records):
            shared = cached_object(records, "evidence-index", lambda: _evidence_parts(records))
            if not isinstance(shared, _EvidenceParts):
                raise TypeError(
                    f"evidence-index cache holds {type(shared).__name__}, expected _EvidenceParts"
                )
        else:
            shared = _evidence_parts(records)
        self.check_runs = shared.check_runs
        self._amended_commands = shared.amended_commands
        self._by_criterion = shared.by_criterion
        self._typed = shared.typed
        self._reviews = shared.reviews

    def criterion_runs(self, criterion: str) -> list[Record]:
        return [run for _, run in self._by_criterion.get(criterion, ())]

    def review_runs(self, effort: str, subject: str) -> list[Record]:
        return list(self._reviews.get((effort, subject), ()))

    def check_run(self, record: Record) -> CheckRun:
        typed = self._typed.get(record["id"])
        return read_check_run(record) if typed is None else typed

    def acceptance_runs(self, acceptance: Record) -> list[Record]:
        groups = [self._by_criterion.get(name, []) for name in check_run_criteria(acceptance)]
        require_revision = self.command_was_amended(acceptance)
        runs: list[Record] = []
        for _, run in merge(*groups, key=lambda item: item[0]):
            provenance = run.get("provenance")
            if isinstance(provenance, dict) and "acceptance_revision" in provenance:
                if provenance["acceptance_revision"] == acceptance["revision"]:
                    runs.append(run)
            elif not require_revision:
                runs.append(run)
        return runs

    def command_was_amended(self, acceptance: Record) -> bool:
        return acceptance["id"] in self._amended_commands

    def suite_runs_by_name(self) -> dict[str, list[Record]]:
        """Suite runs keyed by subject and by criterion id."""
        grouped: dict[str, list[Record]] = {}
        for run in self.check_runs:
            typed = self.check_run(run)
            if typed.evidence_kind != SUITE_EVIDENCE_KIND:
                continue
            names = {run["subject"]}
            criterion = typed.criterion_id
            if criterion:
                names.add(criterion)
            for name in names:
                if name:
                    grouped.setdefault(name, []).append(run)
        return grouped


def suite_subject(phase_slug: str) -> str:
    slug = (phase_slug or "").strip()
    if not slug:
        raise ValueError("phase_slug is required")
    if slug.endswith(SUITE_SUBJECT_SUFFIX):
        return slug
    return f"{slug}{SUITE_SUBJECT_SUFFIX}"


def _names(run: CheckRun, subject: str) -> bool:
    return subject in _run_names(run.record, run.criterion_id)


def latest(runs: Sequence[Record]) -> Record | None:
    if not runs:
        return None
    return max(runs, key=record_order)


def _at_head(index: EvidenceIndex, runs: Sequence[Record], head: str | None) -> list[Record]:
    if head is None:
        return list(runs)
    return [run for run in runs if revision_matches(index.check_run(run).revision, head)]


def acceptance_runs(index: EvidenceIndex, acceptance: Record) -> list[Record]:
    return index.acceptance_runs(acceptance)


def _where(head: str | None) -> str:
    return "at any revision" if head is None else f"at {head or 'unknown head'}"


def _decide(index: EvidenceIndex, run: Record | None, what: str, head: str | None) -> Answer:
    if run is None:
        return Answer(False, None, f"no {what} {_where(head)}")
    result = index.check_run(run).result
    if result == "pass":
        return Answer(True, run)
    return Answer(False, run, f"latest {what} result is {result}")


def acceptance_latest(index: EvidenceIndex, acceptance: Record, head: str | None) -> Answer:
    candidates = _at_head(index, acceptance_runs(index, acceptance), head)
    what = (
        "check-run for the current acceptance revision"
        if index.command_was_amended(acceptance)
        else "check-run"
    )
    return _decide(index, latest(candidates), what, head)


def acceptance_runner_at_head(index: EvidenceIndex, acceptance: Record, head: str | None) -> Answer:
    candidates = _at_head(index, acceptance_runs(index, acceptance), head)
    passing = [
        run
        for run in candidates
        if index.check_run(run).runner == RUNNER and index.check_run(run).result == "pass"
    ]
    deciding = latest(passing)
    if deciding is None:
        revision = (
            " for the current acceptance revision" if index.command_was_amended(acceptance) else ""
        )
        return Answer(False, None, f"no passing runner check-run{revision} {_where(head)}")
    return Answer(True, deciding)


def latest_criterion_run(
    index: EvidenceIndex,
    criterion: str,
    *,
    phase: str,
    effort: str,
    head: str | None,
) -> Record | None:
    """Latest at-head run for one phase's criterion.

    A run that names another phase, another effort, or no phase is not evidence
    for this one. New R-criterion check-runs must name a phase; write validation
    rejects an R-criterion write that omits it.
    """
    owned = index.criterion_runs(criterion)
    matched: list[Record] = []
    for run in _at_head(index, owned, head):
        parsed = index.check_run(run)
        if parsed.phase == phase and parsed.effort == effort:
            matched.append(run)
    return latest(matched)


def criterion_runner_at_head(index: EvidenceIndex, criterion: str, head: str | None) -> Answer:
    owned = index.criterion_runs(criterion)
    runner_runs = [run for run in owned if index.check_run(run).runner == RUNNER]
    return _decide(index, latest(_at_head(index, runner_runs, head)), "runner check-run", head)


def versioned_criterion_runner_at_head(
    index: EvidenceIndex, criterion: str, head: str, source_revision: str
) -> Answer:
    runs = [
        run
        for run in index.criterion_runs(criterion)
        if index.check_run(run).runner == RUNNER
        and index.check_run(run).revision == head
        and isinstance(provenance := run.get("provenance"), dict)
        and provenance.get("acceptance_revision") == source_revision
    ]
    return _decide(index, latest(runs), "runner check-run", head)


def review_check_runs(index: EvidenceIndex, phase_slug: str, effort: str) -> list[Record]:
    return index.review_runs(effort, phase_slug + REVIEW_SUBJECT_SUFFIX)


def latest_review(index: EvidenceIndex, phase_slug: str, effort: str) -> Record | None:
    return latest(review_check_runs(index, phase_slug, effort))


def review_at_head(index: EvidenceIndex, phase_slug: str, effort: str, head: str | None) -> Answer:
    candidates = _at_head(index, review_check_runs(index, phase_slug, effort), head)
    return _decide(index, latest(candidates), "review check-run", head)


def check_at_head(index: EvidenceIndex, check_id: str, subject: str, head: str) -> Answer:
    runs = [
        run
        for run in _at_head(index, index.check_runs, head)
        if index.check_run(run).trigger in (None, "phase-verify")
        and (index.check_run(run).check == check_id or _names(index.check_run(run), subject))
    ]
    passing = [run for run in runs if index.check_run(run).result == "pass"]
    deciding = latest(passing)
    if deciding is not None:
        return Answer(True, deciding)
    latest_run = latest(runs)
    if latest_run is None:
        return Answer(False, None, f"no {check_id} check-run {_where(head)}")
    result = index.check_run(latest_run).result
    return Answer(False, latest_run, f"latest {check_id} check-run {_where(head)} is {result}")


def phase_checks_at_head(
    index: EvidenceIndex, phase_slug: str, effort: str, head: str
) -> dict[str, Record]:
    """Latest phase-verify or review run of each check name at the head."""
    reviews = {run["id"] for run in review_check_runs(index, phase_slug, effort)}
    grouped: dict[str, list[Record]] = {}
    for run in _at_head(index, index.check_runs, head):
        parsed = index.check_run(run)
        verified = (
            parsed.phase == phase_slug
            and parsed.effort == effort
            and parsed.trigger in (None, "phase-verify")
        )
        if verified or run["id"] in reviews:
            grouped.setdefault(parsed.check_name, []).append(run)
    return {name: max(runs, key=record_order) for name, runs in sorted(grouped.items())}

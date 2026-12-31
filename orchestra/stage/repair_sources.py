from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from orchestra.canon.errors import StoreError
from orchestra.canon.fields import (
    record_optional_text,
    record_optional_text_list,
    record_required_text,
)
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.validation import ValidationError
from orchestra.composer.records import IDEA
from orchestra.conductor.verification.review.reviewer import ReviewerFinding
from orchestra.score.planning.repair import REPAIR_TYPE
from orchestra.tools.errors import OrchestraError
from orchestra.tools.slug import title_slug
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE, FINDING_TYPE, finding_basis
from orchestra.tuner.evidence.ingest import retry_on_stale_store
from orchestra.tuner.evidence.records import read_finding

_SUBJECT_ROOM = 50


class RepairSourceError(OrchestraError):
    pass


def _source(check: str) -> str:
    return f"check:{check}"


def _line(run: Record, finding: Record) -> str:
    line = (
        f"- check {record_required_text(run, 'check')} failed at level {run['subject']} "
        f"on {record_required_text(run, 'revision')} "
        f"(finding {finding['id']}, {CHECK_RUN_TYPE} {run['id']})"
    )
    fingerprints = record_optional_text_list(run, "new_fingerprints")
    if fingerprints:
        line += f"; new findings: {', '.join(fingerprints)}"
    return line


def _scope(finding: Record) -> JsonObject:
    read = read_finding(finding)
    if read.effort:
        return {"effort": read.effort}
    return {"area": read.area} if read.area else {}


def _free_subject(taken: set[str], check: str) -> str:
    base = title_slug(f"repair {check}", limit=_SUBJECT_ROOM)
    subject, number = base, 1
    while subject in taken:
        number += 1
        subject = f"{base}-{number}"
    return subject


@dataclass
class _Repair:
    subject: str
    open: bool
    body: str
    record_id: str | None
    scope: JsonObject
    check: str
    fields: JsonObject
    changed: bool = False
    resolution: str | None = None

    def operation(self) -> JsonObject:
        if self.record_id is not None:
            return {"op": "update", "id": self.record_id, "body": self.body}
        payload: JsonObject = {
            "title": f"Check {self.check} fails",
            **self.fields,
            "source": _source(self.check),
            **self.scope,
        }
        return {
            "op": "create",
            "type": REPAIR_TYPE,
            "subject": self.subject,
            "payload": payload,
            "body": self.body,
        }


def open_check_repairs(project: Project, runs: Sequence[Record]) -> None:
    try:
        retry_on_stale_store(lambda: _open_check_repairs(project, runs))
    except (StoreError, ValidationError) as error:
        raise RepairSourceError(str(error)) from error


def _open_check_repairs(project: Project, runs: Sequence[Record]) -> None:
    token = project.change_token()
    records = project.records()
    findings = {
        finding_basis(record): record for record in records if record["record_type"] == FINDING_TYPE
    }
    taken = {record["subject"] for record in records if record["record_type"] == REPAIR_TYPE}
    by_source: dict[str, list[_Repair]] = {}
    for record in sorted(
        records,
        key=lambda item: (item["recorded_at"], item.get("derived", {}).get("write_order", 0)),
    ):
        source = (
            record_optional_text(record, "source") if record["record_type"] == REPAIR_TYPE else None
        )
        if source is not None and source.startswith("check:"):
            resolution = record_optional_text(record, "resolution")
            by_source.setdefault(source, []).append(
                _Repair(
                    record["subject"],
                    resolution is None and record["lifecycle_state"] == "active",
                    record.get("body") or "",
                    record["id"],
                    {},
                    source.removeprefix("check:"),
                    {},
                    resolution=resolution,
                )
            )
    for run in runs:
        finding = findings.get(f"{CHECK_RUN_TYPE} {run['id']}")
        if finding is None:
            continue
        check = record_required_text(run, "check")
        known = by_source.setdefault(_source(check), [])
        if any(f"(finding {finding['id']}," in repair.body for repair in known):
            continue
        line = _line(run, finding)
        current = next((repair for repair in known if repair.open), None)
        if current is not None:
            current.body = f"{current.body}\n{line}"
            current.changed = True
            continue
        subject = _free_subject(taken, check)
        taken.add(subject)
        fixed = next(
            (repair for repair in reversed(known) if repair.resolution == "fixed"),
            None,
        )
        payload: JsonObject = {"repro": run["id"], "cause": finding["id"]}
        if fixed is not None:
            payload["recurrence_of"] = fixed.subject
        known.append(
            _Repair(
                subject,
                True,
                f"## Observed\n\nCheck {check} failed.\n\n"
                f"## Expected\n\nCheck {check} passes.\n\n## Evidence\n\n{line}",
                None,
                _scope(finding),
                check,
                payload,
                True,
            )
        )
    operations = [
        repair.operation() for group in by_source.values() for repair in group if repair.changed
    ]
    if operations:
        project.apply_at_snapshot(operations, token)


_REPAIR_FINDINGS = {"behavior-bug", "invariant-violation", "data-loss", "visual-defect"}


def record_review_follow_up(
    project: Project, subject: str, finding: ReviewerFinding, *, phase: str, effort: str
) -> None:
    retry_on_stale_store(
        lambda: _write_review_follow_up(project, subject, finding, phase=phase, effort=effort)
    )


def _write_review_follow_up(
    project: Project, subject: str, finding: ReviewerFinding, *, phase: str, effort: str
) -> None:
    token = project.change_token()
    if project.find(REPAIR_TYPE, subject) is not None or project.find(IDEA, subject) is not None:
        return
    payload: JsonObject = {"effort": effort, "source": f"review:{phase}"}
    details = (
        f"Task: {finding['task']}\n\n"
        f"Kind: {finding['kind']}\n\n"
        f"Requirement: {finding.get('requirement', '')}\n\n"
        f"Locations: {', '.join(finding.get('locations', []))}"
    )
    if finding["kind"] in _REPAIR_FINDINGS:
        record_type = REPAIR_TYPE
        payload["title"] = finding["observed"].splitlines()[0]
        body = (
            f"## Observed\n\n{finding['observed']}\n\n"
            f"## Expected\n\n{finding['expected']}\n\n## Evidence\n\n{details}"
        )
    else:
        record_type = IDEA
        payload["status"] = "open"
        title = next(
            (line.strip() for line in finding["observed"].splitlines() if line.strip()), subject
        )
        body = (
            f"# {title}\n\n## Problem\n\n{finding['observed']}\n\n"
            f"## Success\n\n{finding['expected']}\n\n## Evidence\n\n{details}"
        )
    project.apply_at_snapshot(
        [
            {
                "op": "create",
                "type": record_type,
                "subject": subject,
                "payload": payload,
                "body": body,
            }
        ],
        token,
    )

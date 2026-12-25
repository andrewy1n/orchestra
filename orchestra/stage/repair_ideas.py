from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from orchestra.canon.errors import StaleWriteError, StoreError
from orchestra.canon.fields import (
    record_optional_text,
    record_optional_text_list,
    record_required_text,
)
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.validation import ValidationError
from orchestra.composer.idea import IdeaError, slugify
from orchestra.composer.records import IDEA
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE, FINDING_TYPE, finding_basis
from orchestra.tuner.evidence.ingest import retry_on_stale_store
from orchestra.tuner.evidence.records import read_finding

_SUBJECT_ROOM = 50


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
    base = slugify(f"repair {check}")[:_SUBJECT_ROOM].rstrip("-")
    subject, number = base, 1
    while subject in taken:
        number += 1
        subject = f"{base}-{number}"
    return subject


@dataclass
class _Idea:
    subject: str
    open: bool
    body: str
    record_id: str | None
    scope: JsonObject
    check: str
    changed: bool = False

    def operation(self) -> JsonObject:
        if self.record_id is not None:
            return {"op": "update", "id": self.record_id, "body": self.body}
        payload: JsonObject = {
            "status": "open",
            "kind": "repair",
            "source": _source(self.check),
            **self.scope,
        }
        return {
            "op": "create",
            "type": IDEA,
            "subject": self.subject,
            "payload": payload,
            "body": self.body,
        }


def open_repair_ideas(project: Project, runs: Sequence[Record]) -> None:
    try:
        retry_on_stale_store(lambda: _open_repair_ideas(project, runs))
    except StaleWriteError as error:
        raise IdeaError(str(error)) from error


def _open_repair_ideas(project: Project, runs: Sequence[Record]) -> None:
    token = project.change_token()
    records = project.records()
    findings = {
        finding_basis(record): record for record in records if record["record_type"] == FINDING_TYPE
    }
    taken = {record["subject"] for record in records if record["record_type"] == IDEA}
    ideas: dict[str, list[_Idea]] = {}
    for record in records:
        source = record_optional_text(record, "source") if record["record_type"] == IDEA else None
        if source is not None and source.startswith("check:"):
            ideas.setdefault(source, []).append(
                _Idea(
                    record["subject"],
                    record_optional_text(record, "status") == "open",
                    record.get("body") or "",
                    record["id"],
                    {},
                    source.removeprefix("check:"),
                )
            )
    for run in runs:
        finding = findings.get(f"{CHECK_RUN_TYPE} {run['id']}")
        if finding is None:
            continue
        check = record_required_text(run, "check")
        known = ideas.setdefault(_source(check), [])
        if any(finding["id"] in idea.body for idea in known):
            continue
        line = _line(run, finding)
        current = next((idea for idea in known if idea.open), None)
        if current is not None:
            current.body = f"{current.body}\n{line}"
            current.changed = True
            continue
        subject = _free_subject(taken, check)
        taken.add(subject)
        known.append(
            _Idea(
                subject,
                True,
                f"# Repair {check}\n\n## Evidence\n\n{line}",
                None,
                _scope(finding),
                check,
                True,
            )
        )
    operations = [idea.operation() for group in ideas.values() for idea in group if idea.changed]
    if operations:
        try:
            project.apply_at_snapshot(operations, token)
        except StaleWriteError:
            raise
        except (StoreError, ValidationError) as error:
            raise IdeaError(str(error)) from error

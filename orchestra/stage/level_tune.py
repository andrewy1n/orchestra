from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from orchestra.canon.fields import record_optional_text, record_required_text
from orchestra.canon.lifecycle import is_inactive
from orchestra.canon.project import Project
from orchestra.canon.record import normalize_body
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.composer.idea import replace_section, slugify
from orchestra.composer.records import IDEA
from orchestra.config.project_config import ProjectConfig
from orchestra.tuner.evidence.escapes import ESCAPE_TYPE
from orchestra.tuner.evidence.level_stats import flaky_revisions, level_runs
from orchestra.tuner.evidence.records import LevelRun

SLOW_MEDIAN_S = 300.0
FAST_MEDIAN_S = 60.0
QUIET_RUNS = 20
FLAKE_WINDOW = 50
MIN_FLAKY_REVISIONS = 2
MIN_ESCAPE_RUNS = 5
LABEL = "tooling"


@dataclass(frozen=True)
class Proposal:
    check: str
    action: str
    detail: str


def _durations(runs: Sequence[LevelRun]) -> list[float]:
    return [run.duration_s for run in runs if run.duration_s is not None]


def _propose(check: str, runs: Sequence[LevelRun], escaped: bool) -> Proposal | None:
    recent = runs[-FLAKE_WINDOW:]
    flaky = flaky_revisions(recent)
    if len(flaky) >= MIN_FLAKY_REVISIONS:
        return Proposal(
            check,
            "fix-flake",
            f"Fix flake in check {check}: {len(flaky)} flaky revisions in {len(recent)} runs.",
        )
    times = _durations(runs)
    middle = median(times) if times else None
    if (
        middle is not None
        and middle > SLOW_MEDIAN_S
        and len(runs) >= QUIET_RUNS
        and all(run.result != "fail" for run in runs[-QUIET_RUNS:])
    ):
        return Proposal(
            check,
            "later",
            f"Move check {check} to a later level: median runtime {middle:g}s "
            f"and no failure in its last {QUIET_RUNS} runs.",
        )
    if middle is not None and middle < FAST_MEDIAN_S and escaped and len(times) >= MIN_ESCAPE_RUNS:
        return Proposal(
            check,
            "earlier",
            f"Move check {check} to an earlier level: median runtime {middle:g}s "
            f"over {len(times)} runs, and it failed in an escape past an earlier level.",
        )
    return None


def proposals(records: Sequence[Record], config: ProjectConfig) -> list[Proposal]:
    by_check: dict[str, list[LevelRun]] = {}
    for run in level_runs(records):
        if run.result != "skip" and not run.reused:
            by_check.setdefault(run.check, []).append(run)
    escaped = {
        record_required_text(record, "check")
        for record in records
        if record["record_type"] == ESCAPE_TYPE
    }
    found = (
        _propose(check, runs, check in escaped)
        for check, runs in sorted(by_check.items())
        if check in config.checks
    )
    return [proposal for proposal in found if proposal is not None]


def _source(check: str) -> str:
    return f"tune:{check}"


def _body(proposal: Proposal) -> str:
    return f"# Tune check {proposal.check}\n\n## Problem\n\n{proposal.detail}"


def _revised(existing: str, proposal: Proposal) -> str:
    """The open idea's body with only its Problem text changed."""
    current = (
        existing.replace("## Proposal", "## Problem", 1)
        if "## Problem" not in existing
        else existing
    )
    return replace_section(current, "Problem", proposal.detail)


def _free_subject(taken: set[str], check: str) -> str:
    base = slugify(f"tune {check}")[:50].rstrip("-")
    subject, number = base, 1
    while subject in taken:
        number += 1
        subject = f"{base}-{number}"
    return subject


def write_ideas(project: Project, found: Sequence[Proposal]) -> list[JsonObject]:
    token = project.change_token()
    records = project.records()
    ideas = [record for record in records if record["record_type"] == IDEA]
    taken = {record["subject"] for record in ideas}
    live = [record for record in ideas if not is_inactive(record["lifecycle_state"])]
    operations: list[JsonObject] = []
    written: list[JsonObject] = []
    for proposal in found:
        open_idea = _open_idea(live, proposal.check)
        if open_idea is not None:
            existing = open_idea.get("body") or ""
            body = _revised(existing, proposal)
            if normalize_body(existing) != normalize_body(body):
                operations.append({"op": "update", "id": open_idea["id"], "body": body})
            written.append(_entry(proposal, open_idea["id"]))
            continue
        subject = _free_subject(taken, proposal.check)
        taken.add(subject)
        payload: JsonObject = {
            "status": "open",
            "source": _source(proposal.check),
            "labels": [LABEL],
        }
        operations.append(
            {
                "op": "create",
                "type": IDEA,
                "subject": subject,
                "payload": payload,
                "body": _body(proposal),
            }
        )
        written.append(_entry(proposal, subject))
    if operations:
        project.apply_at_snapshot(operations, token)
    created = {record["subject"]: record["id"] for record in project.list(IDEA)}
    return [{**entry, "idea": created.get(str(entry["idea"]), entry["idea"])} for entry in written]


def _entry(proposal: Proposal, idea: JsonValue) -> JsonObject:
    return {"check": proposal.check, "action": proposal.action, "idea": idea}


def _open_idea(ideas: Sequence[Record], check: str) -> Record | None:
    for record in ideas:
        if is_inactive(record["lifecycle_state"]):
            continue
        if (
            record_optional_text(record, "source") == _source(check)
            and record_optional_text(record, "status") == "open"
        ):
            return record
    return None

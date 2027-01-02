"""Read the measures that `close` writes into `### Measures` in `## Outcome`."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from orchestra.canon.errors import RecordShapeError
from orchestra.canon.types import Record
from orchestra.conductor.agents.telemetry import (
    TelemetryError,
    ensure_run_time,
    parse_timestamp,
    read_run_state,
    read_run_times,
    run_times_path,
)
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.score.planning.phase import Phase, landing_base_ref
from orchestra.score.planning.phase_shape import parse_shape
from orchestra.tools.errors import ToolError
from orchestra.tools.git import Git

_OUTCOME = re.compile(r"^##[ \t]+Outcome[ \t]*\r?$", re.MULTILINE)
_NEXT_SECTION = re.compile(r"^##[ \t]+", re.MULTILINE)
_MEASURES = re.compile(r"^###[ \t]+Measures[ \t]*\r?$", re.MULTILINE)


@dataclass(frozen=True)
class Measure:
    label: str
    value: str


@dataclass(frozen=True)
class Measures:
    items: tuple[Measure, ...]

    def section(self) -> str:
        lines = ["### Measures", ""]
        lines.extend(f"- {item.label}: {item.value}" for item in self.items)
        return "\n".join(lines)

    def not_measured_actions(self) -> tuple[str, ...]:
        return tuple(
            f"{item.label}: {item.value}"
            for item in self.items
            if item.value.startswith("not measured: ")
        )


def _not_measured(reason: str) -> str:
    return f"not measured: {reason}"


def collect_measures(
    phase: Phase,
    records: Sequence[Record],
    repo: Path,
    merged_head: str,
    *,
    now: datetime | None = None,
) -> Measures:
    moment = datetime.now(UTC) if now is None else now
    return Measures(
        (
            Measure("Estimated lines", _estimated_lines(phase)),
            Measure("Changed lines", _changed_lines(phase, repo, merged_head)),
            Measure("Delivery time", _delivery_time(phase, repo, moment)),
            Measure("Repair rounds", _repair_rounds(records, phase)),
        )
    )


def _estimated_lines(phase: Phase) -> str:
    shape = parse_shape(phase.body, phase.subject)
    if not shape.present:
        return _not_measured("phase has no ## Shape")
    if shape.problems:
        return _not_measured("; ".join(shape.problems))
    if shape.size is None:
        return _not_measured("## Shape has no Size line")
    return str(shape.size)


def _changed_lines(phase: Phase, repo: Path, merged_head: str) -> str:
    try:
        return _changed_lines_value(phase, repo, merged_head)
    except (OSError, ToolError, ValueError) as error:
        return _not_measured(str(error))


def _changed_lines_value(phase: Phase, repo: Path, merged_head: str) -> str:
    git = Git(repo)
    head = git.resolve(merged_head)
    if head is None:
        return _not_measured(f"merged head {merged_head[:12]} is not in the clone")
    base_name = landing_base_ref(phase)
    base = git.resolve(f"origin/{base_name}") or git.resolve(base_name)
    if base is None:
        return _not_measured(f"base {base_name} is not in the clone")
    if git.is_ancestor(head, base):
        return _not_measured(f"base {base_name} already contains the merged head {head[:12]}")
    merge_base = git.try_merge_base(base, head)
    if merge_base is None:
        return _not_measured(f"base {base_name} and merged head have no merge base")
    result = git.run("diff", "--numstat", "--no-renames", merge_base, head)
    if result.returncode != 0:
        raise ValueError(result.stderr.strip() or "git diff --numstat failed")
    total = 0
    for line in result.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        added, removed = parts[0], parts[1]
        if added == "-" or removed == "-":
            continue
        total += int(added) + int(removed)
    return str(total)


def _delivery_time(phase: Phase, repo: Path, now: datetime) -> str:
    path = run_times_path(repo, phase.subject)
    try:
        state = read_run_state(repo, phase.subject)
        if state is not None and state.status in ("done", "blocked", "failed"):
            ensure_run_time(repo, phase.subject, state, match_started=True)
        if not path.is_file():
            return _not_measured("phase has no run time log")
        times = read_run_times(repo, phase.subject)
        total = sum(
            (parse_timestamp(item.ended_at) - parse_timestamp(item.started_at)).total_seconds()
            for item in times
        )
        if state is not None and state.status in ("running", "waiting", "stopped"):
            total += max(0.0, (now - parse_timestamp(state.started_at)).total_seconds())
        return f"{round(max(0.0, total))}s"
    except (OSError, TelemetryError, ValueError) as error:
        return _not_measured(str(error))


def _repair_rounds(records: Sequence[Record], phase: Phase) -> str:
    try:
        return str(len(phase_repair_passes(records, phase.subject)))
    except RecordShapeError as error:
        return _not_measured(str(error))


def insert_measures(body: str, section: str) -> str:
    outcome = _OUTCOME.search(body)
    if outcome is None:
        return body
    following = _NEXT_SECTION.search(body, outcome.end())
    end = following.start() if following is not None else len(body)
    before = body[:end]
    if _MEASURES.search(before, outcome.end()):
        return body
    stripped = before.rstrip("\r\n")
    trailing = before[len(stripped) :]
    suffix = body[end:]
    block = section.strip()
    if trailing:
        return f"{stripped}\n\n{block}{trailing}{suffix}"
    return f"{stripped}\n\n{block}\n{suffix}"

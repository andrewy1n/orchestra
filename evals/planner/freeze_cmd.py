from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TypeAlias

from orchestra.canon.backend import Backend, open_backend
from orchestra.canon.errors import StoreError
from orchestra.canon.index import RecordIndex
from orchestra.canon.lifecycle import is_superseded
from orchestra.canon.project import StoreBindingError, open_store
from orchestra.canon.types import JsonObject, Record
from orchestra.score.planning.standing_constraint import is_current_constraint
from orchestra.tools import RunFn
from orchestra.tools.errors import ToolError
from orchestra.tools.git import Git

SubParsers: TypeAlias = "argparse._SubParsersAction[argparse.ArgumentParser]"
DEFAULT_CASES = Path(__file__).parent / "cases"

_PROJECT_TYPES = (
    "composer:component",
    "composer:interface",
    "composer:architecture-decision",
    "score:standing-constraint",
)
_ARTIFACT = re.compile(r"(?<![\w./-])(?:docs|\.orchestra/artifacts)/[\w./-]*\w\.\w+")


class FreezeError(Exception):
    pass


@dataclass(frozen=True)
class _Frozen:
    plan_time: str
    blueprint: str
    outline: str
    records: list[Record]


def register(subparsers: SubParsers) -> None:
    parser = subparsers.add_parser("freeze", help="freeze a phase into a case")
    parser.add_argument("phase")
    parser.add_argument("--case-id", required=True)
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--force", action="store_true", help="overwrite an existing case")


def run(args: argparse.Namespace, run: RunFn, confirm: Callable[[str], bool]) -> int:
    try:
        _freeze_case(args.repo, args.phase, args.cases, args.case_id, args.force, run)
    except (FreezeError, StoreError, StoreBindingError, ToolError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def _freeze_case(
    repo: Path, phase: str, cases: Path, case_id: str, force: bool, run: RunFn
) -> None:
    if case_id in ("", "..") or Path(case_id).name != case_id:
        raise FreezeError(f"case id must be a folder name: {case_id!r}")
    folder = cases / case_id
    if folder.exists() and not force:
        raise FreezeError(f"case already exists: {folder} (use --force to overwrite)")

    project = open_store(repo, read_only=True)
    backend = open_backend(project.store_path, read_only=True)
    with backend.read_transaction():
        frozen = _read_phase(backend, phase)

    git = Git(repo, run=run)
    base = git.text("rev-list", "-1", "--first-parent", f"--before={frozen.plan_time}", "main")
    if not base:
        raise FreezeError(f"main has no commit at or before {frozen.plan_time}")
    missing = [
        path
        for path in dict.fromkeys(_ARTIFACT.findall(frozen.outline))
        if git.show_bytes(base, path) is None
    ]

    folder.mkdir(parents=True, exist_ok=True)
    _write_json(folder / "records.json", [_entry(record) for record in frozen.records])
    (folder / "blueprint.md").write_text(frozen.blueprint, encoding="utf-8")
    _write_json(
        folder / "case.json",
        {"phase": phase, "plan_time": frozen.plan_time, "base_revision": base, "deviations": []},
    )
    print(f"froze {len(frozen.records)} records into {folder}")
    for path in missing:
        print(f"missing from base tree: {path}")


def _read_phase(backend: Backend, slug: str) -> _Frozen:
    blueprints: list[tuple[Record, str]] = []
    for _, chain in backend.iter_chains():
        first_op = next(
            (op for op in chain if op.get("outcome") == "accepted" and op["record"] is not None),
            None,
        )
        if first_op is None or first_op["record"] is None:
            continue
        first = first_op["record"]
        if first["record_type"] == "score:blueprint" and first["payload"].get("phase") == slug:
            applied_at = first_op.get("applied_at")
            if not isinstance(applied_at, str):
                raise FreezeError(f"blueprint {first['id']} has no applied_at timestamp")
            blueprints.append((first, applied_at))
    if not blueprints:
        raise FreezeError(f"phase {slug!r} has no blueprint")
    blueprint, cutoff = min(
        blueprints, key=lambda item: (_instant(item[0]["recorded_at"]), _instant(item[1]))
    )
    plan_time = blueprint["recorded_at"]

    phases = RecordIndex(_active_at(backend, "score:phase", plan_time, cutoff))
    phase = _require(phases, "score:phase", slug, plan_time)
    selected = [phase]
    milestone = phase["payload"].get("milestone")
    if isinstance(milestone, str):
        milestones = RecordIndex(_active_at(backend, "score:milestone", plan_time, cutoff))
        selected.append(_require(milestones, "score:milestone", milestone, plan_time))
        selected.extend(
            other
            for other in phases.of_type("score:phase")
            if other["payload"].get("milestone") == milestone and other["id"] != phase["id"]
        )

    efforts = RecordIndex(_active_at(backend, "score:effort", plan_time, cutoff))
    names = dict.fromkeys(str(record["payload"].get("effort")) for record in selected)
    selected.extend(_require(efforts, "score:effort", name, plan_time) for name in names)
    for record_type in _PROJECT_TYPES:
        records = _active_at(backend, record_type, plan_time, cutoff)
        if record_type == "score:standing-constraint":
            records = [record for record in records if is_current_constraint(record)]
        selected.extend(records)
    return _Frozen(plan_time, blueprint.get("body", ""), phase.get("body", ""), selected)


def _active_at(
    backend: Backend, record_type: str, plan_time: str, applied_cutoff: str
) -> list[Record]:
    active: list[Record] = []
    plan_instant = _instant(plan_time)
    cutoff_instant = _instant(applied_cutoff)
    for _, chain in backend.iter_chains():
        revision: Record | None = None
        for op in chain:
            if op.get("outcome") != "accepted":
                continue
            record = op["record"]
            applied_at = op.get("applied_at")
            if isinstance(applied_at, str):
                operation_time = _instant(applied_at)
            elif record is not None:
                operation_time = _instant(record["recorded_at"])
            else:
                raise FreezeError("delete operation has no applied_at timestamp")
            if operation_time > cutoff_instant:
                continue
            if op["kind"] == "delete" or record is None:
                revision = None
                continue
            if (
                record["record_type"] == record_type
                and _instant(record["recorded_at"]) <= plan_instant
            ):
                revision = record
        if revision is not None and not is_superseded(revision["lifecycle_state"]):
            active.append(revision)
    return active


def _instant(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise FreezeError(f"invalid timestamp {value!r}") from error
    if parsed.tzinfo is None:
        raise FreezeError(f"timestamp has no timezone: {value!r}")
    return parsed.astimezone(timezone.utc)


def _require(index: RecordIndex, record_type: str, subject: str, plan_time: str) -> Record:
    found = index.resolve_subject(record_type, subject)
    if found is None:
        raise FreezeError(f"no {record_type} {subject!r} was active at {plan_time}")
    return found


def _entry(record: Record) -> JsonObject:
    # Relationships point at superseded records, which the case does not hold.
    return {
        "id": record["id"],
        "record_type": record["record_type"],
        "subject": record["subject"],
        "payload": record["payload"],
        "body": record.get("body", ""),
        "lifecycle_state": record["lifecycle_state"],
        "recorded_at": record["recorded_at"],
    }


def _write_json(path: Path, value: JsonObject | list[JsonObject]) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")

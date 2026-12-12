from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


class CaseSetError(Exception):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("\n".join(errors))
        self.errors = errors


@dataclass(frozen=True)
class Deviation:
    id: str
    text: str
    cause: str


@dataclass(frozen=True)
class Case:
    id: str
    phase: str
    plan_time: str
    base_revision: str
    deviations: tuple[Deviation, ...]
    records: Path
    blueprint: Path
    calibration: dict[str, Calibration]


@dataclass(frozen=True)
class Calibration:
    addendum: str
    label: str


def _read_object(path: Path, errors: list[str]) -> dict[str, object] | None:
    label = f"{path.parent.name}: {path.name}"
    try:
        raw: object = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        errors.append(f"{path.parent.name}: missing {path.name}")
    except (OSError, ValueError) as exc:
        errors.append(f"{label}: {exc}")
    else:
        if isinstance(raw, dict):
            return raw
        errors.append(f"{label}: expected a JSON object")
    return None


def _required_string(fields: dict[str, object], key: str, label: str, errors: list[str]) -> str:
    value = fields.get(key)
    if isinstance(value, str) and value.strip():
        return value
    errors.append(f"{label}: {key} must be a nonempty string")
    return ""


def _load_deviations(
    raw: object, case_id: str, calibration: dict[str, Calibration] | None, errors: list[str]
) -> tuple[Deviation, ...]:
    if not isinstance(raw, list) or not raw:
        errors.append(f"{case_id}: deviations must be a nonempty list")
        return ()
    entries: list[object] = raw
    deviations: list[Deviation] = []
    seen_ids: set[str] = set()
    for index, entry in enumerate(entries, start=1):
        label = f"{case_id}: deviation {index}"
        if not isinstance(entry, dict):
            errors.append(f"{label}: expected an object")
            continue
        fields: dict[str, object] = entry
        deviation_id = _required_string(fields, "id", label, errors)
        if deviation_id:
            label = f"{case_id}: deviation {deviation_id}"
            if deviation_id in seen_ids:
                errors.append(f"{label}: duplicate deviation id")
            else:
                seen_ids.add(deviation_id)
        text = _required_string(fields, "text", label, errors)
        cause = fields.get("cause")
        if deviation_id and calibration is not None and deviation_id not in calibration:
            errors.append(f"{label}: missing calibration addendum")
        if not isinstance(cause, str) or cause not in ("A", "B", "C"):
            errors.append(f"{label}: unknown cause {cause!r}")
            continue
        deviations.append(Deviation(deviation_id, text, cause))
    return tuple(deviations)


def _load_case(folder: Path, errors: list[str]) -> Case | None:
    start = len(errors)
    records = folder / "records.json"
    blueprint = folder / "blueprint.md"
    for path in (records, blueprint):
        if not path.is_file():
            errors.append(f"{folder.name}: missing {path.name}")

    raw_calibration = _read_object(folder / "calibration.json", errors)
    calibration: dict[str, Calibration] = {}
    if raw_calibration is not None:
        for deviation_id, entry in raw_calibration.items():
            label = f"{folder.name}: calibration.json"
            if isinstance(entry, str):
                calibration[deviation_id] = Calibration(entry, "prevented")
            elif isinstance(entry, dict):
                addendum = _required_string(entry, "addendum", label, errors)
                expected = entry.get("label")
                if expected not in ("prevented", "not_prevented"):
                    errors.append(f"{label}: label must be prevented or not_prevented")
                else:
                    calibration[deviation_id] = Calibration(addendum, expected)
            else:
                errors.append(f"{label}: {deviation_id} must be a string or object")

    meta = _read_object(folder / "case.json", errors)
    if meta is None:
        return None
    phase = _required_string(meta, "phase", folder.name, errors)
    plan_time = _required_string(meta, "plan_time", folder.name, errors)
    base_revision = _required_string(meta, "base_revision", folder.name, errors)
    deviations = _load_deviations(
        meta.get("deviations"),
        folder.name,
        calibration if raw_calibration is not None else None,
        errors,
    )
    if len(errors) != start:
        return None
    return Case(
        folder.name, phase, plan_time, base_revision, deviations, records, blueprint, calibration
    )


def load_case_set(directory: Path) -> list[Case]:
    errors: list[str] = []
    cases: list[Case] = []
    try:
        folders = sorted(path for path in directory.iterdir() if path.is_dir())
    except OSError as exc:
        raise CaseSetError([f"cannot read cases in {directory}: {exc}"]) from exc
    if not folders:
        errors.append(f"no cases found in {directory}")
    for folder in folders:
        case = _load_case(folder, errors)
        if case is not None:
            cases.append(case)
    if errors:
        raise CaseSetError(errors)
    return cases

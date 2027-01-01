from __future__ import annotations

import hashlib
import re
import textwrap
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import NamedTuple

from orchestra.canon.errors import RecordShapeError
from orchestra.canon.fields import (
    record_optional_text_list,
    record_required_text,
    record_required_text_list,
)
from orchestra.canon.sections import body_sections, body_subsections
from orchestra.canon.types import Record
from orchestra.score.lookups import latest_record, records_by_field
from orchestra.score.planning.protected_paths import is_broad

BLUEPRINT_TYPE = "score:blueprint"
BLUEPRINT_DOMAINS = ("ui", "api-data", "guard-security", "refactor", "general")

_REQUIREMENT_LINE = re.compile(
    r"^[ \t]*"
    r"(?:[-*][ \t]+)?"
    r"(?:"
    r"\*\*(R\d+):\*\*"
    r"|"
    r"\*\*(R\d+)\*\*[ \t]*:"
    r"|"
    r"(R\d+):"
    r")"
    r"[ \t]*(.*)$"
)
_SHARED_LINE = re.compile(r"^[ \t]*(?:[-*][ \t]+)?(R\d+(?:[ \t]*,[ \t]*R\d+)+)[ \t]*:[ \t]*(.*)$")
_REQUIREMENT_ID = re.compile(r"R\d+")


@dataclass(frozen=True)
class DemoSpec:
    probe: str
    scenarios: tuple[tuple[str, str], ...]


class TourScenario(NamedTuple):
    id: str
    sentence: str
    new: bool

    @property
    def description(self) -> str:
        return self.sentence


@dataclass(frozen=True)
class TourSpec:
    scenarios: tuple[TourScenario, ...]

    @property
    def entries(self) -> tuple[TourScenario, ...]:
        return self.scenarios


@dataclass(frozen=True)
class _Declarations:
    demo: DemoSpec | None
    tour: TourSpec | None


def blueprint_demonstrations(contract_body: str) -> DemoSpec | None:
    result = parse_demonstrations(contract_body)
    if isinstance(result, str):
        raise ValueError(result)
    return result


def blueprint_tour(contract_body: str) -> TourSpec | None:
    result = parse_tour(contract_body)
    if isinstance(result, str):
        raise ValueError(result)
    return result


def parse_demonstrations(contract_body: str) -> DemoSpec | str | None:
    """Parse the declaration or return a problem for the contract validator."""
    declarations = _parse_declarations(contract_body)
    if isinstance(declarations, str):
        return declarations
    return None if declarations is None else declarations.demo


def parse_tour(contract_body: str) -> TourSpec | str | None:
    declarations = _parse_declarations(contract_body)
    if isinstance(declarations, str):
        return declarations
    return None if declarations is None else declarations.tour


def _parse_declarations(contract_body: str) -> _Declarations | str | None:
    prefix = "### Demonstrations"
    if sum(line.rstrip() == prefix for line in contract_body.splitlines()) > 1:
        return f"{prefix} must appear only once"
    section = body_subsections(contract_body).get("Demonstrations")
    if section is None:
        return None
    stripped = section.strip()
    lines = [line.strip() for line in stripped.splitlines() if line.strip()]
    if stripped.lower() == "none" or (
        len(lines) == 1 and re.fullmatch(r"none:[ \t]+\S.*", lines[0], re.IGNORECASE) is not None
    ):
        return None
    probes: list[str] = []
    scenarios: dict[str, str] = {}
    ui_scenarios: list[TourScenario] = []
    for line in lines:
        probe = re.fullmatch(r"- Probe: `([^`]+)`", line)
        if probe is not None:
            probes.append(probe[1])
            continue
        ui = re.fullmatch(r"- UI( new)? `([a-z0-9][a-z0-9_-]*)`:[ \t]+(.+)", line)
        if ui is not None:
            identifier, description = ui[2], ui[3]
            if identifier in scenarios or any(item.id == identifier for item in ui_scenarios):
                return f"{prefix} has duplicate scenario ID {identifier!r}"
            ui_scenarios.append(TourScenario(identifier, description, ui[1] is not None))
            continue
        scenario = re.fullmatch(r"- `([a-z0-9][a-z0-9_-]*)`:[ \t]+(.+)", line)
        if scenario is None:
            return f"{prefix} has an invalid Probe or scenario line: {line!r}"
        identifier, description = scenario[1], scenario[2]
        if identifier in scenarios or any(item.id == identifier for item in ui_scenarios):
            return f"{prefix} has duplicate scenario ID {identifier!r}"
        scenarios[identifier] = description
    if len(ui_scenarios) > 6:
        return f"{prefix} requires 1 to 6 UI scenarios; extra ID {ui_scenarios[6].id!r}"
    if probes or scenarios:
        if len(probes) != 1:
            first = next(iter(scenarios), None)
            detail = f" for scenario {first!r}" if first is not None else ""
            return f"{prefix} requires exactly one Probe line{detail}"
        path = probes[0]
        if (
            not path.endswith(".py")
            or path.startswith("/")
            or "\\" in path
            or "\x00" in path
            or ".." in PurePosixPath(path).parts
            or PurePosixPath(path).as_posix() != path
        ):
            return f"{prefix} Probe must be a repo-relative .py path: {path!r}"
        if not 1 <= len(scenarios) <= 20:
            first = next(iter(scenarios), None)
            detail = f"; ID {first!r}" if first is not None else ""
            return f"{prefix} requires 1 to 20 scenarios{detail}"
        demo = DemoSpec(path, tuple(scenarios.items()))
    else:
        demo = None
    if not lines:
        return f"{prefix} requires exactly one Probe line"
    tour = TourSpec(tuple(ui_scenarios)) if ui_scenarios else None
    return _Declarations(demo, tour)


@dataclass(frozen=True)
class Blueprint:
    record: Record
    phase: str
    effort: str
    domain: str
    requirements: tuple[str, ...]
    artifacts: tuple[str, ...]
    standing_constraints: tuple[str, ...]
    protected_paths: tuple[str, ...]
    contract_sha256: str
    contract: str
    implementation_plan: str
    artifact_pins: tuple[str, ...] = ()


def _domain(record: Record) -> str:
    value = record_required_text(record, "domain")
    if value not in BLUEPRINT_DOMAINS:
        raise RecordShapeError(
            record["id"],
            "domain",
            "must be ui, api-data, guard-security, refactor or general",
        )
    return value


def _section(record: Record, name: str) -> str:
    body: object = record.get("body", "")
    if not isinstance(body, str):
        raise RecordShapeError(record["id"], "body", "must be a string")
    sections = body_sections(body)
    if name not in sections:
        raise RecordShapeError(record["id"], "body", f"missing required section {name!r}")
    text = sections[name]
    if not text:
        raise RecordShapeError(record["id"], "body", f"required section {name!r} is empty")
    return text


def _protected_paths(record: Record) -> tuple[str, ...]:
    paths = record_optional_text_list(record, "protected_paths")
    broad = [item for item in paths if is_broad(item)]
    if broad:
        raise RecordShapeError(
            record["id"],
            "protected_paths",
            f"broad paths are not allowed: {', '.join(broad)}",
        )
    return tuple(paths)


def _matching_requirements(record_id: str, requirements: tuple[str, ...], contract: str) -> None:
    seen: set[str] = set()
    for requirement_id in requirements:
        if requirement_id in seen:
            raise RecordShapeError(record_id, "requirements", "contains duplicate requirement ids")
        seen.add(requirement_id)
    parsed_ids = [req_id for req_id, _ in contract_requirements(contract)]
    if seen != set(parsed_ids):
        missing = [req_id for req_id in parsed_ids if req_id not in seen]
        extra = [req_id for req_id in requirements if req_id not in set(parsed_ids)]
        details: list[str] = []
        if missing:
            details.append(f"missing {', '.join(missing)}")
        if extra:
            details.append(f"extra {', '.join(extra)}")
        raise RecordShapeError(
            record_id,
            "requirements",
            f"does not match contract requirements: {'; '.join(details)}",
        )


def read_blueprint(record: Record) -> Blueprint:
    phase = record_required_text(record, "phase")
    effort = record_required_text(record, "effort")
    domain = _domain(record)
    requirements = record_required_text_list(record, "requirements")
    artifacts = record_optional_text_list(record, "artifacts")
    artifact_pins = record_optional_text_list(record, "artifact_pins")
    if artifacts and artifact_pins:
        raise RecordShapeError(record["id"], "artifact_pins", "cannot mix paths and revision pins")
    if len(set(artifact_pins)) != len(artifact_pins):
        raise RecordShapeError(record["id"], "artifact_pins", "contains duplicate artifact pins")
    standing_constraints = record_optional_text_list(record, "standing_constraints")
    protected_paths = _protected_paths(record)
    contract_sha256 = record_required_text(record, "contract_sha256")
    contract = _section(record, "Contract")
    implementation_plan = _section(record, "Implementation Plan")
    _matching_requirements(record["id"], requirements, contract)
    return Blueprint(
        record=record,
        phase=phase,
        effort=effort,
        domain=domain,
        requirements=requirements,
        artifacts=artifacts,
        artifact_pins=artifact_pins,
        standing_constraints=standing_constraints,
        protected_paths=protected_paths,
        contract_sha256=contract_sha256,
        contract=contract,
        implementation_plan=implementation_plan,
    )


def current_blueprint_record(records: Sequence[Record], phase: str) -> Record | None:
    return latest_record(
        candidate
        for candidate in records_by_field(records, BLUEPRINT_TYPE, "phase", phase)
        if candidate["lifecycle_state"] == "active"
    )


def current_blueprint(records: Sequence[Record], phase: str) -> Blueprint | None:
    record = current_blueprint_record(records, phase)
    if record is None:
        return None
    return read_blueprint(record)


def _requirement(line: str) -> tuple[str, str] | None:
    match = _REQUIREMENT_LINE.match(line)
    if match is None:
        return None
    requirement_id = match.group(1) or match.group(2) or match.group(3)
    text = match.group(4)
    if requirement_id is None or text is None:
        return None
    return requirement_id, text.strip()


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _normalize_contract(contract_body: str) -> str:
    lines = [line.rstrip() for line in contract_body.replace("\r\n", "\n").split("\n")]
    start = 0
    end = len(lines)
    while start < end and lines[start] == "":
        start += 1
    while end > start and lines[end - 1] == "":
        end -= 1
    return "\n".join(lines[start:end])


def _frame(part: bytes) -> bytes:
    return len(part).to_bytes(8, "big") + part


def compute_contract_sha256(
    contract_body: str,
    artifact_contents: Mapping[str, bytes] | None = None,
    *,
    pinned_contents: Mapping[str, bytes] | None = None,
) -> str:
    frames = [b"contract", _normalize_contract(contract_body).encode()]
    if pinned_contents:
        if artifact_contents:
            raise ValueError("cannot mix paths and revision pins")
        frames[0] = b"contract-with-artifact-pins-v1"
    contents = pinned_contents or artifact_contents
    if contents:
        for identity in sorted(contents):
            frames.append(identity.encode())
            frames.append(contents[identity])
    digest = hashlib.sha256(b"".join(_frame(part) for part in frames)).hexdigest()
    return f"sha256:{digest}"


def contract_requirements(contract_body: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    for line in contract_body.splitlines():
        parsed = _requirement(line)
        if parsed is None or parsed[0] in seen:
            continue
        seen.add(parsed[0])
        found.append(parsed)
    return found


def _without_edge_blanks(lines: list[str]) -> str:
    start = 0
    end = len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return "\n".join(lines[start:end])


def _block(lines: list[str], index: int) -> list[str]:
    block = [lines[index]]
    parent = _indent(lines[index])
    index += 1
    while index < len(lines):
        follower = lines[index]
        if not follower.strip():
            probe = index + 1
            while probe < len(lines) and not lines[probe].strip():
                probe += 1
            if (
                probe < len(lines)
                and _requirement(lines[probe]) is None
                and _indent(lines[probe]) > parent
            ):
                block.extend(lines[index:probe])
                index = probe
                continue
            break
        if _requirement(follower) is not None or _indent(follower) <= parent:
            break
        block.append(follower)
        index += 1
    return block


def _entry(line: str) -> tuple[tuple[str, ...], str] | None:
    single = _requirement(line)
    if single is not None:
        return (single[0],), single[1]
    shared = _SHARED_LINE.match(line)
    if shared is None:
        return None
    ids, text = shared.groups()
    return tuple(_REQUIREMENT_ID.findall(ids)), text.strip()


def requirement_entries(body: str, *, nested_only: bool = False) -> dict[str, str]:
    """Text for each id, optionally omitting its summary. Shared ids get the same text."""
    lines = body.splitlines()
    found: dict[str, str] = {}
    index = 0
    while index < len(lines):
        entry = _entry(lines[index])
        if entry is None:
            index += 1
            continue
        block = _block(lines, index)
        index += len(block)
        ids, first = entry
        nested = textwrap.dedent("\n".join(block[1:]))
        text = (nested if nested_only else f"{first}\n{nested}").strip()
        for requirement_id in ids:
            found.setdefault(requirement_id, text)
    return found


def filter_contract_for_requirements(contract_body: str, requirement_ids: Sequence[str]) -> str:
    if not requirement_ids:
        return contract_body.strip()
    known = {req_id for req_id, _ in contract_requirements(contract_body)}
    missing: list[str] = []
    reported: set[str] = set()
    for requirement_id in requirement_ids:
        if requirement_id in known or requirement_id in reported:
            continue
        reported.add(requirement_id)
        missing.append(requirement_id)
    if missing:
        raise ValueError(f"unknown requirement id(s): {', '.join(missing)}")
    wanted = set(requirement_ids)
    lines = contract_body.splitlines()
    kept: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        parsed = _requirement(line)
        if parsed is None:
            kept.append(line)
            index += 1
            continue
        block = _block(lines, index)
        index += len(block)
        if parsed[0] in wanted:
            kept.extend(block)
    return _without_edge_blanks(kept)

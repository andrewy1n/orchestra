"""The JSON evidence block an executor returns to the parent session."""

from __future__ import annotations

import json
import math
from pathlib import Path

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.tools.errors import OrchestraError

KINDS = ("deliver", "repair", "evaluate", "incidental")
RESULTS = ("pass", "fail", "blocked", "abandoned")
VERDICTS = ("pass", "fail", "delta", "inconclusive")
REQUIRED = ("subject", "kind", "result", "verdict", "evidence")
TEXT_FIELDS = (
    "subject",
    "revision",
    "evidence",
    "observations",
    "root_cause",
    "metrics",
    "claim",
    "attempted_action",
    "retry_when",
    "blocker",
    "runner",
    "model",
    "policy",
)
LIST_FIELDS = ("pool", "dropped", "tier_moves")
AMOUNT_FIELDS = ("cost_usd", "job_duration_s")

EVIDENCE_SCHEMA: JsonObject = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "orchestra task evidence",
    "type": "object",
    "additionalProperties": False,
    "required": list(REQUIRED),
    "properties": {
        **{name: {"type": "string"} for name in TEXT_FIELDS},
        "kind": {"enum": list(KINDS)},
        "result": {"enum": list(RESULTS)},
        "verdict": {"enum": list(VERDICTS)},
        **{name: {"type": "array", "items": {"type": "string"}} for name in LIST_FIELDS},
        "needs_human": {"type": "boolean"},
        "tokens_total": {"type": "integer", "minimum": 0},
        **{name: {"type": "number", "minimum": 0} for name in AMOUNT_FIELDS},
    },
}


class EvidenceError(OrchestraError, ValueError):
    """The evidence file is not a valid evidence block."""


def parse_evidence(path: Path) -> JsonObject:
    try:
        data: JsonValue = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise EvidenceError(f"cannot read evidence {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise EvidenceError("evidence must be a JSON object")
    problems: list[str] = []
    problems += [f"missing required field {name!r}" for name in REQUIRED if name not in data]
    problems += [f"unknown field {name!r}" for name in data if name not in _known()]
    for name in TEXT_FIELDS:
        if name in data and not isinstance(data[name], str):
            problems.append(f"field {name!r} must be a string")
    problems += [
        f"field {name!r} must be a list of strings"
        for name in LIST_FIELDS
        if name in data and not _is_texts(data[name])
    ]
    if "needs_human" in data and not isinstance(data["needs_human"], bool):
        problems.append("field 'needs_human' must be a boolean")
    if "tokens_total" in data:
        tokens_total = data["tokens_total"]
        if not isinstance(tokens_total, int) or isinstance(tokens_total, bool) or tokens_total < 0:
            problems.append("field 'tokens_total' must be a non-negative integer")
    problems += [
        f"field {name!r} must be a non-negative number"
        for name in AMOUNT_FIELDS
        if name in data and not _is_amount(data[name])
    ]
    for name, allowed in (("kind", KINDS), ("result", RESULTS), ("verdict", VERDICTS)):
        if name in data and data[name] not in allowed:
            problems.append(f"field {name!r} must be one of {', '.join(allowed)}")
    if problems:
        raise EvidenceError("; ".join(problems))
    return data


def _is_texts(value: JsonValue) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _is_amount(value: JsonValue) -> bool:
    if not isinstance(value, int | float) or isinstance(value, bool):
        return False
    return math.isfinite(value) and value >= 0


def _known() -> set[str]:
    return {
        *TEXT_FIELDS,
        *LIST_FIELDS,
        *AMOUNT_FIELDS,
        "kind",
        "result",
        "verdict",
        "needs_human",
        "tokens_total",
    }


def evidence_body(evidence: JsonObject) -> str:
    return "\n".join(f"{name}: {value}" for name, value in evidence.items())

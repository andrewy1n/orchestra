from __future__ import annotations

from collections.abc import Sequence

from orchestra.canon.fields import (
    record_optional_text,
    record_optional_text_list,
    record_required_text,
)
from orchestra.canon.types import Record
from orchestra.config.project_config import DEFAULT_GATE, ProjectConfig, effective_gate
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE

ESCAPE_TYPE = "tuner:escape"
EARLIER_TRIGGERS = ("task-close", "phase-verify", "land")
_GLOB = "*?["


def _prefix(pattern: str) -> str:
    cut = next((i for i, char in enumerate(pattern) if char in _GLOB), len(pattern))
    return pattern[:cut]


def scopes_overlap(first: Sequence[str], second: Sequence[str]) -> bool:
    if not first or not second:
        return True
    return any(
        _prefix(a).startswith(_prefix(b)) or _prefix(b).startswith(_prefix(a))
        for a in first
        for b in second
    )


def _blocking(config: ProjectConfig, check: str, levels: Sequence[str]) -> bool:
    spec = config.checks[check]
    gates = [
        effective_gate(spec, config.levels[level])
        for level in levels
        if level in config.levels and check in config.levels[level].checks
    ]
    return DEFAULT_GATE in (gates or [DEFAULT_GATE]) or "block" in gates


def earlier_levels(
    records: Sequence[Record], config: ProjectConfig, phase: str, failing_check: str
) -> list[str] | None:
    """Return the earlier levels that passed the failing check's scope, or None when none did."""
    failing = config.checks.get(failing_check)
    if failing is None:
        return None
    latest: dict[tuple[str, tuple[str, ...]], Record] = {}
    for record in sorted(records, key=lambda item: item.get("derived", {}).get("write_order", 0)):
        if record["record_type"] != CHECK_RUN_TYPE or record["subject"] != phase:
            continue
        if record_optional_text(record, "trigger") not in EARLIER_TRIGGERS:
            continue
        check = record_required_text(record, "check")
        levels = record_optional_text_list(record, "levels")
        if check not in config.checks or not _blocking(config, check, levels):
            continue
        if not scopes_overlap(failing.scope, config.checks[check].scope):
            continue
        latest[(check, levels)] = record
    results = {key: record_required_text(run, "result") for key, run in latest.items()}
    if not results or any(result not in ("pass", "skip") for result in results.values()):
        return None
    passed = sorted(
        {level for (_, levels), result in results.items() if result == "pass" for level in levels}
    )
    return passed or None

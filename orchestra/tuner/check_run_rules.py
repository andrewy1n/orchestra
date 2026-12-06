from __future__ import annotations

import re
from collections.abc import Callable, Sequence

from orchestra.canon.types import JsonObject, Record
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE

_R_CRITERION = re.compile(r"^R\d+$")


def tuner_rules(
    record: Record | JsonObject,
    _resolve_subject: Callable[[str, str], Record | None],
    *,
    for_write: bool = False,
) -> Sequence[str]:
    """Require a non-empty phase on new R-criterion check-runs."""
    if not for_write or record.get("record_type") != CHECK_RUN_TYPE:
        return []
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return []
    criterion = payload.get("criterion_id")
    if not isinstance(criterion, str) or not _R_CRITERION.match(criterion):
        return []
    phase = payload.get("phase")
    if isinstance(phase, str) and phase.strip():
        return []
    return [f"payload field 'phase' is required for R-criterion check-run {criterion!r}"]

"""Classify assertion-level pytest reds for oracle-backed tdd (R2)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence

from orchestra.canon.check_run import (
    CHECK_RUN_TYPE,
    check_run_outcome,
    check_run_record,
    unrecorded_outcome,
)
from orchestra.canon.types import JsonValue, Record

# Short-test-summary / inline failure reasons that are not assertion-level.
_NON_ASSERTION_RE = re.compile(
    r"ImportError|ModuleNotFoundError|SyntaxError|ERROR collecting",
)

# Assertion failure markers in pytest tails (traceback + summary reason).
_ASSERTION_RE = re.compile(
    r"AssertionError|(?:^|\n)E\s+assert\b",
)

_SUMMARY_LINE_RE = re.compile(
    r"^(FAILED|ERROR)\s+(\S+)(?:\s+-\s+(.*))?$",
    re.MULTILINE,
)


def _normalize_nodes(failing_node_ids: Sequence[str] | None) -> list[str]:
    return [str(n).strip() for n in (failing_node_ids or []) if str(n).strip()]


def _node_matches(reported: str, wanted: str) -> bool:
    """Match full node ids or collection ERROR paths (file without ``::``)."""
    # Collection errors report the module path; accept prefix of a node id.
    return reported == wanted or ("::" not in reported and wanted.startswith(reported))


def _section_for_node(output: str, node: str) -> str:
    """Best-effort slice of output mentioning this node (summary + nearby)."""
    chunks: list[str] = []
    for match in _SUMMARY_LINE_RE.finditer(output or ""):
        kind, reported, reason = match.group(1), match.group(2), match.group(3) or ""
        if _node_matches(reported, node) or _node_matches(node, reported):
            chunks.append(f"{kind} {reported} - {reason}")
    # Include traceback lines that name the node or its module path.
    module = node.split("::", 1)[0]
    for line in (output or "").splitlines():
        if node in line or (module and module in line):
            chunks.append(line)
    return "\n".join(chunks) if chunks else (output or "")


def is_assertion_level_failure(
    output: str,
    failing_node_ids: Sequence[str] | None,
) -> bool:
    """True when at least one failing node shows an assertion failure.

    ImportError, ModuleNotFoundError, SyntaxError, and collection ERROR alone
    are not assertion-level.
    """
    nodes = _normalize_nodes(failing_node_ids)
    if not nodes:
        return False
    text = output or ""
    for node in nodes:
        section = _section_for_node(text, node)
        if not section.strip():
            continue
        # Collection / import / syntax alone → not assertion-level for this node.
        if _NON_ASSERTION_RE.search(section) and not _ASSERTION_RE.search(section):
            continue
        if _ASSERTION_RE.search(section):
            return True
        # Summary FAILED without a non-assertion reason, but assert markers
        # elsewhere near this node already handled; require an assert marker.
    return False


def _parse_failing_nodes(raw: JsonValue) -> list[str]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, (list, tuple)):
        return _normalize_nodes([str(item) for item in raw])
    if isinstance(raw, str):
        try:
            loaded: JsonValue = json.loads(raw)
        # nosemgrep: orchestra.fail-loud-except -- no readable node list means red is not proven, which fails closed
        except json.JSONDecodeError:
            return []
        if isinstance(loaded, list):
            return _normalize_nodes([str(item) for item in loaded])
    return []


def is_assertion_level_red(check_run: Mapping[str, JsonValue] | Record) -> bool:
    """True when check-run is result=fail with assertion-level failing nodes.

    Accepts a full check-run record (``payload`` + ``body``) or a flat
    payload-shaped mapping.
    """
    if check_run.get("record_type") == CHECK_RUN_TYPE:
        record = check_run_record(check_run)
        result, stored = check_run_outcome(record)
        nodes = _normalize_nodes(stored)
        body = record.get("body", "")
    else:
        result, raw, body = unrecorded_outcome(check_run)
        nodes = _parse_failing_nodes(raw)
    if result != "fail" or not nodes:
        return False
    return is_assertion_level_failure(body, nodes)

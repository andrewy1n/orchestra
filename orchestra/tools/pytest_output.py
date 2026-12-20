"""Read pytest terminal output."""

from __future__ import annotations

import re
from pathlib import Path

_BALANCED = r"\[(?:[^\[\]]|\[[^\[\]]*\])*\]"
_BRACKETED = rf"[^\s:\[]+(?:::[^\s:\[]+)+(?:{_BALANCED}|\[.*?\])?(?= - |[ \t]*\r?$)"
_NODE = rf"({_BRACKETED}|\S+::\S+)"
_NODE_ID_RE = re.compile(rf"(?:FAILED|ERROR)\s+{_NODE}", re.MULTILINE)
_SUMMARY_NODE_RE = re.compile(rf"^(?:FAILED|ERROR)\s+{_NODE}", re.MULTILINE)


def parse_failing_node_ids(output: str) -> list[str]:
    """Extract pytest node ids from failure/error lines (stable order, unique).

    Brackets balance to two levels; a deeper or unbalanced parameter falls back to the first
    closing bracket followed by a separator.
    """
    seen: set[str] = set()
    ordered: list[str] = []
    for match in _SUMMARY_NODE_RE.finditer(output or ""):
        node = match.group(1).strip()
        if node not in seen:
            seen.add(node)
            ordered.append(node)
    if ordered:
        return ordered
    for match in _NODE_ID_RE.finditer(output or ""):
        node = match.group(1).strip()
        if node not in seen:
            seen.add(node)
            ordered.append(node)
    return ordered


_SUMMARY_MESSAGE_RE = re.compile(rf"^(?:FAILED|ERROR)\s+{_NODE} - (.*?)\s*$", re.MULTILINE)


def failure_messages(output: str) -> dict[str, str]:
    """Map each node id in the short test summary to its failure message."""
    return {
        match.group(1).strip(): match.group(2)
        for match in _SUMMARY_MESSAGE_RE.finditer(output or "")
    }


_ROOTDIR = re.compile(r"^rootdir: (.+)$", re.MULTILINE)


def pytest_rootdir(output: str, cwd: Path) -> Path:
    match = _ROOTDIR.search(output)
    return cwd / match.group(1).strip() if match else cwd

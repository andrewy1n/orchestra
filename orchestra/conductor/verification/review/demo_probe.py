"""Capture deterministic snapshots from a probe script on either revision."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Mapping, Sequence
from difflib import unified_diff
from pathlib import Path
from typing import Literal, TypedDict

from orchestra.tools import CliTool

Revision = Literal["base", "head"]


class Capture(TypedDict):
    kind: Literal["http", "text", "diff", "html"]
    output: str


def capture_http(method: str, path: str, status: int, body: str) -> Capture:
    return {"kind": "http", "output": f"{method} {path}\nHTTP {status}\n\n{body}"}


def capture_cli(argv: Sequence[str], cwd: Path, timeout: float = 30) -> Capture:
    if not argv:
        raise ValueError("capture_cli requires a command")
    result = CliTool(cwd, timeout=timeout).capture_group(argv)
    return {
        "kind": "text",
        "output": f"Exit code: {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}",
    }


def capture_diff(before: str, after: str) -> Capture:
    # Preserve differences between terminated and unterminated final lines.
    lines = unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True), "before", "after"
    )
    return {
        "kind": "diff",
        "output": "".join(
            line if line.endswith("\n") else f"{line}\n\\ No newline at end of file\n"
            for line in lines
        ),
    }


def run_probe(scenarios: Mapping[str, Callable[[Revision], Mapping[str, object]]]) -> None:
    """Run callbacks keyed by scenario ID, passing each the requested revision."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--revision", choices=("base", "head"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    revision: Revision = "base" if args.revision == "base" else "head"
    out: Path = args.out
    snapshots: list[dict[str, object]] = []
    for identifier, callback in scenarios.items():
        entry = callback(revision)
        snapshot: dict[str, object] = {"id": identifier}
        for field in ("title", "short", "trigger", "summary", "kind", "output", "files"):
            if field not in entry:
                parser.error(f"scenario {identifier!r} is missing {field}")
            snapshot[field] = entry[field]
        snapshots.append(snapshot)
    out.write_text(json.dumps(snapshots), encoding="utf-8")

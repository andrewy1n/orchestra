from __future__ import annotations

import shlex
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.project_config import CheckSpec
from orchestra.tuner.evidence.sarif import (
    Finding,
    baseline_path,
    compare,
    load_baseline,
    parse_sarif,
)

REPORT_PLACEHOLDER = "{sarif}"
KEPT_DIRECTORY = Path(".suite") / "sarif"
_LISTED_FINDINGS = 20


@dataclass(frozen=True)
class SarifVerdict:
    passed: bool
    exit_code: int
    reason: str = ""
    new_findings: int | None = None
    new_fingerprints: tuple[str, ...] = ()
    stale_baseline: tuple[str, ...] = ()


def discard_report(root: Path, check: str) -> None:
    _kept_path(root, check).unlink(missing_ok=True)


def judge_sarif(
    root: Path,
    check: CheckSpec,
    command: str,
    *,
    expand: Callable[[str], str],
    execute: Callable[[str], int],
    partial: bool,
) -> SarifVerdict:
    discard_report(root, check.id)
    with tempfile.TemporaryDirectory() as scratch:
        report = Path(scratch) / "report.sarif"
        pieces = command.split(REPORT_PLACEHOLDER)
        exit_code = execute(shlex.quote(str(report)).join(expand(piece) for piece in pieces))
        if exit_code not in check.ok_exit_codes:
            allowed = ", ".join(str(code) for code in check.ok_exit_codes)
            reason = f"exit code {exit_code} is not in ok_exit_codes [{allowed}]"
            return SarifVerdict(False, exit_code, reason)
        return _compare_report(root, check.id, report, exit_code, partial)


def _compare_report(
    root: Path, check: str, report: Path, exit_code: int, partial: bool
) -> SarifVerdict:
    data = report.read_bytes()
    findings = parse_sarif(data.decode("utf-8"))
    if not partial:
        kept = _kept_path(root, check)
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_bytes(data)
    comparison = compare(findings, load_baseline(root, check))
    if not comparison.new:
        stale = () if partial else comparison.stale
        return SarifVerdict(True, exit_code, new_findings=0, stale_baseline=stale)
    return SarifVerdict(
        False,
        exit_code,
        reason=_describe(comparison.new),
        new_findings=len(comparison.new),
        new_fingerprints=tuple(finding.fingerprint for finding in comparison.new),
    )


def _describe(findings: tuple[Finding, ...]) -> str:
    listed = [f"{item.rule} at {item.path}:{item.line}" for item in findings[:_LISTED_FINDINGS]]
    if len(findings) > _LISTED_FINDINGS:
        listed.append(f"{len(findings) - _LISTED_FINDINGS} more")
    return f"new findings ({len(findings)}): " + "; ".join(listed)


def _kept_path(root: Path, check: str) -> Path:
    return root / KEPT_DIRECTORY / f"{baseline_path(root, check).stem}.sarif"

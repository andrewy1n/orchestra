from __future__ import annotations

import hashlib
import os
import shlex
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from orchestra.conductor.verification.levels.suite_dir import ignore_run_files
from orchestra.config.project_config import CheckSpec
from orchestra.tools import Git
from orchestra.tuner.evidence.sarif import (
    Finding,
    baseline_of,
    baseline_path,
    compare,
    load_baseline,
    parse_sarif,
    render_baseline,
)

REPORT_PLACEHOLDER = "{sarif}"
KEPT_DIRECTORY = Path(".suite") / "sarif"
_LISTED_FINDINGS = 20
_STATE_EXCLUDES = (":(exclude).suite", ":(exclude).tuner/baselines")


@dataclass(frozen=True)
class SarifVerdict:
    passed: bool
    exit_code: int
    reason: str = ""
    new_findings: int | None = None
    new_fingerprints: tuple[str, ...] = ()
    stale_baseline: tuple[str, ...] = ()


def discard_report(root: Path, check: str) -> None:
    kept = _kept_path(root, check)
    kept.unlink(missing_ok=True)
    _state_path(kept).unlink(missing_ok=True)


def rewrite_baseline(root: Path, check: str) -> int:
    kept = _kept_path(root, check)
    if not kept.is_file():
        raise ValueError(f"no latest SARIF for {check}; run the check without narrowing first")
    recorded = _state_path(kept)
    current = _tree_state(root)
    if current is None or not recorded.is_file() or recorded.read_text() != current:
        raise ValueError(
            f"the tree changed since the latest run of {check}, or its state is unknown; "
            "run the check again"
        )
    findings = parse_sarif(kept.read_text(encoding="utf-8"))
    target = baseline_path(root, check)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    temporary.write_text(render_baseline(baseline_of(check, findings)), encoding="utf-8")
    os.replace(temporary, target)
    return len(findings)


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
    state = None if partial else _tree_state(root)
    with tempfile.TemporaryDirectory() as scratch:
        report = Path(scratch) / "report.sarif"
        pieces = command.split(REPORT_PLACEHOLDER)
        exit_code = execute(shlex.quote(str(report)).join(expand(piece) for piece in pieces))
        if exit_code not in check.ok_exit_codes:
            allowed = ", ".join(str(code) for code in check.ok_exit_codes)
            reason = f"exit code {exit_code} is not in ok_exit_codes [{allowed}]"
            return SarifVerdict(False, exit_code, reason)
        return _compare_report(root, check.id, report, exit_code, partial, state)


def _compare_report(
    root: Path, check: str, report: Path, exit_code: int, partial: bool, state: str | None
) -> SarifVerdict:
    data = report.read_bytes()
    findings = parse_sarif(data.decode("utf-8"))
    if not partial:
        kept = _kept_path(root, check)
        ignore_run_files(root)
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_bytes(data)
        if state is not None:
            _state_path(kept).write_text(state)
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


def _state_path(kept: Path) -> Path:
    return kept.with_suffix(".state")


def _tree_state(root: Path) -> str | None:
    git = Git(root)
    if not git.is_repository():
        return None
    head = git.resolve("HEAD")
    if head is None:
        return None
    top = git.root()
    scope = ("--", ".", *_STATE_EXCLUDES)
    changed = git.text("diff", "--name-only", "--no-renames", "--relative", "-z", "HEAD", *scope)
    untracked = git.text("ls-files", "--others", "--exclude-standard", "-z", *scope)
    digest = hashlib.sha256(head.encode())
    for name in sorted({*changed.split("\0"), *untracked.split("\0")} - {""}):
        path = root / name
        if path.is_symlink():
            content = os.readlink(path).encode()
        elif path.is_file():
            content = path.read_bytes()
        else:
            content = b""
        entry = f"\0{name}\0{path.is_file()}\0{hashlib.sha256(content).hexdigest()}"
        digest.update(entry.encode())
    return f"{top.name}:{digest.hexdigest()}"

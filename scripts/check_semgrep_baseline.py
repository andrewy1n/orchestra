from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_BASELINE = ".semgrep/assertions-baseline.json"
SEMGREP_VERSION = "1.186.0"
SEMGREP_ARGS = [
    "scan",
    "--metrics=off",
    "--disable-version-check",
    "--strict",
    "--json",
    "--config",
    ".semgrep/assertions",
    "tests",
]

Finding = dict[str, object]
Runner = Callable[[Path], str]


class BaselineError(Exception):
    pass


def semgrep_command() -> list[str]:
    if shutil.which("semgrep") is not None:
        return ["semgrep", *SEMGREP_ARGS]
    return ["uvx", f"semgrep@{SEMGREP_VERSION}", *SEMGREP_ARGS]


def run_semgrep(root: Path) -> str:
    command = semgrep_command()
    try:
        result = subprocess.run(command, cwd=root, text=True, capture_output=True, check=False)
    except OSError as error:
        raise BaselineError(f"cannot run {command[0]}: {error}") from error
    if result.returncode != 0:
        raise BaselineError(
            f"{' '.join(command)} exited {result.returncode}:\n{result.stderr[-2000:]}"
        )
    return result.stdout


def parse(raw: str) -> list[Finding]:
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as error:
        raise BaselineError(f"semgrep output is not JSON: {error}") from error
    if not isinstance(payload, dict):
        raise BaselineError("semgrep output is not a JSON object")
    errors = payload.get("errors")
    if errors:
        raise BaselineError(f"semgrep reported errors: {json.dumps(errors)[:2000]}")
    results = payload.get("results")
    if not isinstance(results, list):
        raise BaselineError("semgrep output has no results list")
    findings: list[Finding] = []
    for item in results:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise BaselineError(f"malformed semgrep finding: {item!r}")
        if not isinstance(item.get("check_id"), str):
            raise BaselineError(f"malformed semgrep finding: {item!r}")
        findings.append(item)
    return findings


def key(finding: Finding) -> str:
    return f"{finding['path']}::{finding['check_id']}"


def count(findings: Sequence[Finding]) -> Counter[str]:
    return Counter(key(finding) for finding in findings)


def group(raw: str) -> dict[str, int]:
    return dict(count(parse(raw)))


def load_baseline(path: Path) -> dict[str, int]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        raise BaselineError(f"{path}: cannot read: {error}") from error
    except json.JSONDecodeError as error:
        raise BaselineError(f"{path}: not JSON: {error}") from error
    if not isinstance(payload, dict):
        raise BaselineError(f"{path}: expected a JSON object")
    baseline: dict[str, int] = {}
    for entry, value in payload.items():
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise BaselineError(f"{path}: {entry}: count must be a positive integer")
        baseline[entry] = value
    return baseline


def compare(findings: Sequence[Finding], baseline: dict[str, int]) -> list[str]:
    found = count(findings)
    problems: list[str] = []
    for entry in sorted(found):
        allowed = baseline.get(entry, 0)
        if found[entry] > allowed:
            problems.append(f"{entry}: {found[entry]} findings, baseline allows {allowed}")
    for entry in sorted(baseline):
        if baseline[entry] > found.get(entry, 0):
            problems.append(
                f"{entry}: stale baseline entry, baseline {baseline[entry]} "
                f"but found {found.get(entry, 0)}; lower or remove it"
            )
    return problems


def main(argv: Sequence[str] | None = None, runner: Runner = run_semgrep) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=REPO)
    parser.add_argument("--baseline", type=Path, default=None)
    args = parser.parse_args(argv)
    root: Path = args.root
    baseline_path: Path = args.baseline if args.baseline is not None else root / DEFAULT_BASELINE
    try:
        baseline = load_baseline(baseline_path)
        findings = parse(runner(root))
    except (BaselineError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    problems = compare(findings, baseline)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

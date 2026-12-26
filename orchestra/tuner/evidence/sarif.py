from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

from orchestra.tools.errors import OrchestraError

SARIF_VERSION = "2.1.0"
BASELINE_VERSION = 1
BASELINE_DIRECTORY = Path(".tuner") / "baselines"
PLACEHOLDER_FINGERPRINTS = frozenset({"requires login"})


class SarifError(OrchestraError, ValueError):
    pass


@dataclass(frozen=True)
class Finding:
    fingerprint: str
    rule: str
    path: str
    line: int


@dataclass(frozen=True)
class BaselineEntry:
    rule: str
    path: str


@dataclass(frozen=True)
class Baseline:
    check: str
    fingerprints: Mapping[str, BaselineEntry]


@dataclass(frozen=True)
class Comparison:
    new: tuple[Finding, ...]
    stale: tuple[str, ...]


@dataclass(frozen=True)
class _Result:
    identity: str
    rule: str
    path: str
    line: int


def parse_sarif(text: str) -> tuple[Finding, ...]:
    document = _object(_decode(text), "SARIF document")
    if document.get("version") != SARIF_VERSION:
        raise SarifError(f"SARIF version must be {SARIF_VERSION}")
    runs = _list(document.get("runs"), "runs")
    if not runs:
        raise SarifError("runs is empty: nothing was analyzed")
    results = [
        _parse_result(result, f"runs[{run_index}].results[{index}]")
        for run_index, run in enumerate(runs)
        for index, result in enumerate(_run_results(run, f"runs[{run_index}]"))
    ]
    seen: Counter[str] = Counter()
    findings: list[Finding] = []
    for result in sorted(results, key=lambda item: (item.path, item.line)):
        seen[result.identity] += 1
        fingerprint = f"{result.identity}:{seen[result.identity]}"
        findings.append(Finding(fingerprint, result.rule, result.path, result.line))
    return tuple(findings)


def baseline_path(root: Path, check: str) -> Path:
    if check in ("", ".", "..") or any(char in check for char in "/\\\0"):
        raise SarifError(f"check id cannot name a baseline file: {check!r}")
    return root / BASELINE_DIRECTORY / f"{check}.json"


def load_baseline(root: Path, check: str) -> Baseline:
    path = baseline_path(root, check)
    if not path.exists():
        return Baseline(check, {})
    label = f"baseline {path}"
    document = _object(_decode(path.read_text(encoding="utf-8")), label)
    version = document.get("version")
    if type(version) is not int or version != BASELINE_VERSION:
        raise SarifError(f"{label}: version must be {BASELINE_VERSION}")
    if document.get("check") != check:
        raise SarifError(f"{label}: check must be {check!r}, got {document.get('check')!r}")
    entries = _object(document.get("fingerprints"), f"{label}: fingerprints")
    return Baseline(
        check,
        {
            fingerprint: _parse_entry(entry, f"{label}: fingerprints.{fingerprint}")
            for fingerprint, entry in entries.items()
        },
    )


def baseline_of(check: str, findings: Iterable[Finding]) -> Baseline:
    return Baseline(
        check,
        {finding.fingerprint: BaselineEntry(finding.rule, finding.path) for finding in findings},
    )


def render_baseline(baseline: Baseline) -> str:
    document = {
        "version": BASELINE_VERSION,
        "check": baseline.check,
        "fingerprints": {
            fingerprint: {"rule": entry.rule, "path": entry.path}
            for fingerprint, entry in baseline.fingerprints.items()
        },
    }
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def compare(findings: Iterable[Finding], baseline: Baseline) -> Comparison:
    current = tuple(findings)
    present = {finding.fingerprint for finding in current}
    return Comparison(
        new=tuple(item for item in current if item.fingerprint not in baseline.fingerprints),
        stale=tuple(sorted(set(baseline.fingerprints) - present)),
    )


def _run_results(value: object, label: str) -> list[object]:
    run = _object(value, f"run {label}")
    for index, item in enumerate(_list(run.get("invocations", []), f"{label}.invocations")):
        invocation = _object(item, f"{label}.invocations[{index}]")
        if invocation.get("executionSuccessful") is False:
            raise SarifError(f"{label}.invocations[{index}].executionSuccessful is false")
    return _list(run.get("results"), f"{label}.results")


def _parse_result(value: object, label: str) -> _Result:
    result = _object(value, f"result {label}")
    rule = result.get("ruleId")
    if not isinstance(rule, str) or not rule:
        raise SarifError(f"{label} has no rule id")
    path, line, snippet = _location(result, label)
    for source in ("fingerprints", "partialFingerprints"):
        usable = _usable_fingerprints(result.get(source, {}), f"{label}.{source}")
        if usable:
            return _Result(_digest(source, rule, path, usable), rule, path, line)
    normalized = " ".join(snippet.split())
    if not path or not normalized:
        raise SarifError(f"{label} cannot build a fingerprint: it needs a uri and a snippet")
    return _Result(_digest("snippet", rule, path, normalized), rule, path, line)


def _location(result: Mapping[str, object], label: str) -> tuple[str, int, str]:
    locations = _list(result.get("locations", []), f"{label}.locations")
    first = _object(locations[0] if locations else {}, f"{label}.locations[0]")
    physical = _object(first.get("physicalLocation", {}), f"{label}.physicalLocation")
    artifact = _object(physical.get("artifactLocation", {}), f"{label}.artifactLocation")
    region = _object(physical.get("region", {}), f"{label}.region")
    snippet = _object(region.get("snippet", {}), f"{label}.snippet")
    line = region.get("startLine", 0)
    if type(line) is not int:
        raise SarifError(f"{label}.region.startLine must be an integer")
    return (
        _string(artifact.get("uri", ""), f"{label}.artifactLocation.uri"),
        line,
        _string(snippet.get("text", ""), f"{label}.snippet.text"),
    )


def _usable_fingerprints(value: object, label: str) -> dict[str, str]:
    usable: dict[str, str] = {}
    for key, item in _object(value, label).items():
        text = _string(item, f"{label}.{key}")
        if text.strip() and text not in PLACEHOLDER_FINGERPRINTS:
            usable[key] = text
    return usable


def _digest(source: str, rule: str, path: str, basis: str | dict[str, str]) -> str:
    canonical = json.dumps([source, rule, path, basis], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _parse_entry(value: object, label: str) -> BaselineEntry:
    entry = _object(value, label)
    return BaselineEntry(
        rule=_string(entry.get("rule"), f"{label}.rule"),
        path=_string(entry.get("path"), f"{label}.path"),
    )


def _decode(text: str) -> object:
    return json.loads(text)


def _object(value: object, label: str) -> Mapping[str, object]:
    if not _is_object(value):
        raise SarifError(f"{label} must be a JSON object")
    return value


def _list(value: object, label: str) -> list[object]:
    if not _is_list(value):
        raise SarifError(f"{label} must be a JSON array")
    return value


def _string(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise SarifError(f"{label} must be a string")
    return value


def _is_object(value: object) -> TypeGuard[Mapping[str, object]]:
    return isinstance(value, dict)


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)

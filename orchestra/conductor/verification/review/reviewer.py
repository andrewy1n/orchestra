"""Build a phase-end reviewer brief with restricted inputs (no builder self-grades).

Also parse reviewer output and build parent-side check-run / finding / gate /
integration-report payloads. The reviewer process never writes store records;
these helpers are for the parent session only.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TypeAlias, TypedDict

from orchestra.canon.types import JsonValue, Record
from orchestra.conductor.verification.evidence.revision import revision_matches as revision_matches
from orchestra.score.planning.acceptance import ACCEPTANCE_TYPE, acceptance_phase
from orchestra.score.planning.work_item import WORK_ITEM_TYPE, work_item_phase
from orchestra.tools import Git
from orchestra.tools.errors import OrchestraError

ReviewerRecord: TypeAlias = Record | Mapping[str, JsonValue]


class _FindingBasis(TypedDict, total=False):
    blocking: bool
    requirement: str
    trigger: str
    consequence: str
    escape: str
    locations: list[str]
    follow_up: str


class ReviewerFinding(_FindingBasis):
    task: str
    kind: str
    expected: str
    observed: str
    severity: str


def finding_fingerprint(finding: ReviewerFinding) -> str:
    requirement = finding.get("requirement")
    paths = {
        PurePosixPath(location.rpartition(":")[0]).as_posix()
        for location in finding.get("locations", ())
    }
    basis = requirement or "\0".join(sorted(paths))
    identity = "\0".join((finding["task"], finding["kind"], basis))
    return hashlib.sha256(identity.encode()).hexdigest()[:12]


class ReviewFormatError(OrchestraError, ValueError):
    """A new reviewer reply does not follow the output schema or its evidence rules."""


class _IntegrationBasis(TypedDict):
    interfaces: str
    assumptions: str
    invariants: str
    conflicts: str


class IntegrationFields(_IntegrationBasis, total=False):
    visual: str
    demo: str
    tour: str


class ParsedReviewerOutput(TypedDict):
    verdict: str
    findings: list[ReviewerFinding]
    integration: IntegrationFields
    demoted: list[str]


class ReviewCheckRunPayload(TypedDict):
    criterion_id: str
    revision: str
    result: str
    effort: str
    phase: str
    method: str
    signed_by: str
    evidence_kind: str


class FindingPayload(TypedDict):
    claim: str
    basis: str
    invalidated_when: str
    effort: str
    phase: str
    needs: str


class GradedReviewerOutput(TypedDict):
    verdict: str
    findings: list[ReviewerFinding]
    integration: IntegrationFields


# Kinds the reviewer must never see (builder self-grades, dispatch notes, repair chatter).
EXCLUDED_KINDS = frozenset(
    {
        "execution-report",
        "check-run",
        "assessment",
        "assignment",
        "assignment-amendment",
        "repair-pass",
    }
)

# Store-derived text the brief may include.
ALLOWED_KINDS = frozenset(
    {
        "work-item",
        "acceptance",
        "specification",
        "design",
    }
)

# NEEDS_WORK finding kinds that may become retry-loop fix tasks.
BASIS_FIELDS = ("requirement", "trigger", "consequence")
_DEFECT_BASIS = ("trigger", "consequence")
_REQUIRED_BASIS = {
    "spec-gap": BASIS_FIELDS,
    "behavior-bug": _DEFECT_BASIS,
    "missing-test": (*BASIS_FIELDS, "escape"),
    "invariant-violation": BASIS_FIELDS,
    "data-loss": _DEFECT_BASIS,
    "repo-rule": BASIS_FIELDS,
    "visual-defect": _DEFECT_BASIS,
}
_DEFECT_KINDS = frozenset(
    kind for kind, needed in _REQUIRED_BASIS.items() if needed == _DEFECT_BASIS
)
FIXABLE_FINDING_KINDS = frozenset(_REQUIRED_BASIS)
REVIEWER_SEVERITIES = frozenset({"blocker", "major", "minor", "judgment"})
_FINDINGS_BLOCK = re.compile(
    r"(?is)^\s*findings:\s*(.*?)^\s*integration:\s*",
    re.MULTILINE,
)


_VERDICT = re.compile(r"(?i)verdict:")
_FINDINGS_LINE = re.compile(r"(?im)^[ \t]*findings:")
_INTEGRATION_LINE = re.compile(r"(?im)^[ \t]*integration:")
_FENCE_LINE = re.compile(r"(?m)^[ \t]*```")


_FIELD_LINE = re.compile(
    r"[ \t]*(?:-[ \t]+)?(?P<name>task|kind|expected|observed|severity|blocking|requirement|trigger"
    r"|consequence|escape|follow_up|locations|interfaces|assumptions|invariants|conflicts|visual"
    r"|demo|tour)"
    r":[ \t]*(?P<value>\S.*?)[ \t]*$"
)
_BLOCK_SCALAR = re.compile(r"[|>][+-]?")
_QUOTED = re.compile(r'"((?:[^"\\]|\\.)+)"|\'((?:[^\']|\'\')+)\'')
_LINES = re.compile(r"([1-9][0-9]*)(?:-([1-9][0-9]*))?")


def _short_kind(record_type: str) -> str:
    name = (record_type or "").strip()
    if ":" in name:
        name = name.split(":", 1)[1]
    return name


def is_excluded_kind(record_type: str) -> bool:
    return _short_kind(record_type) in EXCLUDED_KINDS


def filter_reviewer_records(
    records: Sequence[ReviewerRecord],
) -> list[ReviewerRecord]:
    """Drop excluded kinds; keep only allowed task/spec text."""
    kept: list[ReviewerRecord] = []
    for record in records:
        kind = _short_kind(str(record.get("record_type") or record.get("kind") or ""))
        if kind in EXCLUDED_KINDS:
            continue
        if kind and kind not in ALLOWED_KINDS:
            continue
        kept.append(record)
    return kept


def phase_diff_range(base: str, phase_head: str) -> str:
    return f"{base}..{phase_head}"


def git_phase_diff(
    cwd: Path,
    *,
    base: str,
    phase_head: str = "HEAD",
) -> str:
    """Return `git diff <base>..<phase-head>` text (empty string on failure)."""
    result = Git(cwd).run("diff", f"{base}..{phase_head}")
    if result.returncode != 0:
        return ""
    return result.stdout or ""


def _record_text(record: ReviewerRecord) -> str:
    parts: list[str] = []
    title = record.get("title") or record.get("subject") or ""
    subject = record.get("subject") or ""
    if title:
        parts.append(f"**{title}**" + (f" (`{subject}`)" if subject and subject != title else ""))
    criterion = record.get("criterion")
    if criterion:
        parts.append(f"**criterion**: {criterion}")
    body = record.get("body") or record.get("text") or ""
    if body:
        parts.append(str(body).rstrip())
    return "\n\n".join(parts)


def _record_matches_phase(record: ReviewerRecord, phase: str) -> bool:
    if record.get("record_type") == WORK_ITEM_TYPE:
        return work_item_phase(record) == phase
    if record.get("record_type") == ACCEPTANCE_TYPE:
        return acceptance_phase(record) == phase
    payload = record.get("payload")
    return isinstance(payload, Mapping) and payload.get("phase") == phase


def build_reviewer_brief(
    *,
    records: Sequence[ReviewerRecord],
    phase_diff: str | None,
    base: str,
    phase_head: str = "HEAD",
    phase: str | None = None,
) -> str:
    """Compose the reviewer brief from allowed records plus the phase diff.

    Strips execution-report, check-run, assessment, assignment, and repair-pass
    content even if present in ``records``.
    """
    allowed = filter_reviewer_records(records)
    if phase is not None:
        allowed = [record for record in allowed if _record_matches_phase(record, phase)]
    sections: list[str] = [
        "# Reviewer brief",
        "",
        "Inputs are limited to work-item descriptions/Approach goals, "
        "acceptances, requirements/invariants, configured repository rules, and the phase diff. "
        "Execution reports, check-runs, assessments, and assignment notes "
        "are excluded.",
        "",
    ]

    by_kind: dict[str, list[ReviewerRecord]] = {}
    for record in allowed:
        kind = _short_kind(str(record.get("record_type") or record.get("kind") or "work-item"))
        by_kind.setdefault(kind, []).append(record)

    heading = {
        "work-item": "Work items",
        "acceptance": "Acceptance criteria",
        "specification": "Specification",
        "design": "Design / invariants",
    }
    for kind in ("work-item", "acceptance", "specification", "design"):
        items = by_kind.get(kind) or []
        if not items:
            continue
        sections.append(f"## {heading[kind]}")
        sections.append("")
        for item in items:
            text = _record_text(item)
            if text:
                sections.append(text)
                sections.append("")

    if phase_diff is not None:
        diff_label = phase_diff_range(base, phase_head)
        sections.append("## Phase diff")
        sections.append("")
        sections.append(f"`git diff {diff_label}`")
        sections.append("")
        sections.append("```diff")
        sections.append(phase_diff.rstrip() if phase_diff else "(empty)")
        sections.append("```")
        sections.append("")

    return "\n".join(sections)


def _strip_fence(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    return stripped


def _unquote_field(line: str) -> str:
    match = _FIELD_LINE.match(line)
    quoted = _QUOTED.fullmatch(match["value"]) if match is not None else None
    if match is None or quoted is None:
        return line
    double, single = quoted.groups()
    text = double.replace('\\"', '"') if double is not None else single.replace("''", "'")
    return line[: match.start("value")] + text


def _fold_fields(text: str) -> str:
    """Join a field value that continues on deeper lines, such as a YAML block scalar."""
    folded: list[str] = []
    indent: int | None = None
    for line in text.splitlines():
        depth = len(line) - len(line.lstrip())
        if indent is not None and (not line.strip() or depth > indent):
            folded[-1] = f"{folded[-1]} {line.strip()}".rstrip()
            continue
        indent = None
        match = _FIELD_LINE.match(line)
        if match is not None:
            indent = match.start("name")
            if _BLOCK_SCALAR.fullmatch(match["value"]):
                line = line[: match.start("value")].rstrip()
        folded.append(line)
    return "\n".join(_unquote_field(line) for line in folded)


def _last_block(text: str) -> str:
    """Cut the text to its last complete verdict block, or keep it all when it has none."""
    for verdict in reversed(list(_VERDICT.finditer(text))):
        findings = _FINDINGS_LINE.search(text, verdict.end())
        integration = findings and _INTEGRATION_LINE.search(text, findings.end())
        if integration:
            fence = _FENCE_LINE.search(text, integration.end())
            return text[verdict.start() : fence.start() if fence else len(text)].rstrip()
    return text


def _plain_text(text: str) -> str:
    return _last_block(_fold_fields(_strip_fence(text)))


def _is_blocking(finding: ReviewerFinding) -> bool:
    return bool(finding.get("blocking"))


def classify_findings(
    findings: Sequence[ReviewerFinding],
    *,
    rule_names: Collection[str] | None = None,
) -> tuple[list[ReviewerFinding], list[str]]:
    """Demote blocking findings missing their basis or naming an unknown configured rule."""
    classified: list[ReviewerFinding] = []
    demoted: list[str] = []
    for finding in findings:
        updated = finding.copy()
        if _is_blocking(finding):
            kind = finding["kind"]
            needed = _REQUIRED_BASIS.get(kind, BASIS_FIELDS)
            if finding["severity"] == "judgment" and kind in {
                "spec-gap",
                "missing-test",
                "invariant-violation",
            }:
                needed = ("requirement",)
            missing_basis = any(not str(finding.get(name) or "").strip() for name in needed)
            unknown_rule = (
                kind == "repo-rule"
                and rule_names is not None
                and finding.get("requirement") not in rule_names
            )
            if missing_basis or not finding.get("locations") or unknown_rule:
                updated["blocking"] = False
                demoted.append(f"{finding['task']}:{finding['kind']}")
        classified.append(updated)
    return classified, demoted


def _must_block(finding: ReviewerFinding) -> bool:
    return (
        finding["kind"] in _DEFECT_KINDS
        and finding["severity"] != "minor"
        and not finding.get("follow_up")
        and bool(finding.get("locations"))
        and all(str(finding.get(name) or "").strip() for name in _DEFECT_BASIS)
    )


def derive_verdict(findings: Sequence[ReviewerFinding]) -> str:
    """NEEDS_WORK when any finding is blocking, otherwise PASS."""
    return "NEEDS_WORK" if any(_is_blocking(finding) for finding in findings) else "PASS"


def _parse_blocking(rest: str) -> bool | None:
    match = re.search(r"(?im)^\s*blocking:\s*(\S+)", rest)
    if match is None:
        return None
    value = match.group(1).strip().lower()
    if value in {"true", "false"}:
        return value == "true"
    raise ValueError(f"reviewer finding blocking must be true or false, not {value!r}")


def _parse_locations(rest: str) -> list[str]:
    match = re.search(r"(?im)^[ \t]*locations:[ \t]*(.*)$", rest)
    if match is None:
        return []
    raw = match.group(1).strip()
    if not raw:
        return []
    return [part.strip() for part in raw.split(",")]


def _findings_block(text: str) -> str:
    raw = _plain_text(text)
    findings_m = _FINDINGS_BLOCK.search(raw)
    return findings_m.group(1) if findings_m else ""


def _is_repo_relative_path(path: str) -> bool:
    if not path or path.startswith(("/", "\\")):
        return False
    candidate = Path(path)
    if candidate.is_absolute():
        return False
    return ".." not in candidate.parts


def location_lines(location: str) -> range:
    """Lines of a `<path>:<line>` or `<path>:<first>-<last>` location, empty when malformed."""
    match = _LINES.fullmatch(location.rpartition(":")[2])
    if match is None:
        return range(0)
    return range(int(match[1]), int(match[2] or match[1]) + 1)


def _validate_location(entry: str) -> None:
    path, separator, _ = entry.rpartition(":")
    if not separator or not _is_repo_relative_path(path) or not location_lines(entry):
        raise ValueError(f"reviewer finding location is malformed: {entry}")


def has_readable_verdict(text: str) -> bool:
    """Report whether `parse_reviewer_output` can read the verdict block of `text`."""
    raw = _plain_text(text)
    verdict = re.search(r"(?im)^\s*verdict:\s*(?:PASS|NEEDS[_-]WORK)\b", raw)
    blocking = re.findall(r"(?im)^\s*blocking:\s*(\S+)", raw)
    return verdict is not None and all(value.lower() in {"true", "false"} for value in blocking)


def parse_reviewer_output(
    text: str, *, rule_names: Collection[str] | None = None
) -> ParsedReviewerOutput:
    """Parse the structured PASS/NEEDS_WORK block from the reviewer.

    The returned verdict follows the findings, not the verdict line.
    """
    raw = _plain_text(text)
    verdict_m = re.search(r"(?im)^\s*verdict:\s*(\S+)", raw)
    verdict = (verdict_m.group(1) if verdict_m else "").strip().upper()
    if verdict in {"NEEDS_WORK", "NEEDS-WORK"}:
        verdict = "NEEDS_WORK"

    findings: list[ReviewerFinding] = []
    findings_block = _findings_block(raw)
    if findings_block.strip() and findings_block.strip() not in {"[]", "-", "[]\n"}:
        chunks = re.split(r"(?m)^\s*-\s+task:\s*", findings_block)
        for chunk in chunks:
            chunk = chunk.strip()
            if not chunk:
                continue
            task_line, _, rest = chunk.partition("\n")
            task = task_line.strip()
            kind_m = re.search(r"(?im)^\s*kind:\s*(\S+)", rest)
            expected_m = re.search(r"(?im)^\s*expected:\s*(.+)$", rest)
            observed_m = re.search(r"(?im)^\s*observed:\s*(.+)$", rest)
            severity_m = re.search(r"(?im)^\s*severity:\s*(\S+)", rest)
            finding: ReviewerFinding = {
                "task": task,
                "kind": (kind_m.group(1) if kind_m else "").strip(),
                "expected": (expected_m.group(1) if expected_m else "").strip(),
                "observed": (observed_m.group(1) if observed_m else "").strip(),
                "severity": (severity_m.group(1) if severity_m else "").strip(),
            }
            blocking = _parse_blocking(rest)
            if blocking is not None:
                finding["blocking"] = blocking
            for name in (*BASIS_FIELDS, "escape"):
                match = re.search(rf"(?im)^[ \t]*{name}:[ \t]*(.+)$", rest)
                if match:
                    finding[name] = match.group(1).strip()
            follow_up = re.search(r"(?im)^\s*follow_up:[ \t]*(\S+)", rest)
            if follow_up:
                finding["follow_up"] = follow_up.group(1)
            finding["locations"] = _parse_locations(rest)
            findings.append(finding)

    integration: IntegrationFields = {
        "interfaces": "",
        "assumptions": "",
        "invariants": "",
        "conflicts": "",
    }
    integ_m = re.search(r"(?im)^\s*integration:\s*\n(.*)\Z", raw, re.DOTALL)
    if integ_m:
        block = integ_m.group(1)
        for key in ("interfaces", "assumptions", "invariants", "conflicts"):
            km = re.search(rf"(?im)^\s*{key}:\s*(.*)$", block)
            if km:
                integration[key] = km.group(1).strip()
        visual = re.search(r"(?im)^[ \t]*visual:[ \t]*(.*)$", block)
        if visual:
            integration["visual"] = visual.group(1).strip()
        demo = re.search(r"(?im)^[ \t]*demo:[ \t]*(.*)$", block)
        if demo:
            integration["demo"] = demo.group(1).strip()
        tour = re.search(r"(?im)^[ \t]*tour:[ \t]*(.*)$", block)
        if tour:
            integration["tour"] = tour.group(1).strip()

    classified, demoted = classify_findings(findings, rule_names=rule_names)
    if verdict in {"PASS", "NEEDS_WORK"}:
        verdict = derive_verdict(classified)
    return {
        "verdict": verdict,
        "findings": classified,
        "integration": integration,
        "demoted": demoted,
    }


def parse_recorded_review(text: str) -> ParsedReviewerOutput:
    """Parse a stored review body, which the review technique recorded in canonical form."""
    parsed = parse_reviewer_output(text)
    if parsed["demoted"]:
        raise ValueError(
            "recorded review is not canonical: blocking findings "
            f"{', '.join(parsed['demoted'])} lack a basis or locations; review the phase again"
        )
    return _with_recorded_demotions(parsed, _plain_text(text))


def _with_recorded_demotions(parsed: ParsedReviewerOutput, text: str) -> ParsedReviewerOutput:
    prior_demotions = re.findall(r"(?m)^demoted:[ \t]*(\S[^\n]*)$", text)
    parsed["demoted"] = [*prior_demotions, *parsed["demoted"]]
    return parsed


def canonical_review(
    text: str, *, rule_names: Collection[str] | None = None
) -> tuple[ParsedReviewerOutput, str]:
    """Validate a reviewer response and return it with the canonical text to record."""
    parsed = validate_reviewer_output(text, rule_names=rule_names)
    return parsed, render_reviewer_output(parsed)


def _missing_names(text: str, names: Collection[str]) -> list[str]:
    return [
        name
        for name in sorted(names)
        if re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w-]|\.\w)", text) is None
    ]


def _require_visual_line(visual: str, screens: Collection[str]) -> None:
    if not visual:
        raise ValueError("reviewer integration visual must not be empty")
    lowered = visual.lower()
    if "did not open" in lowered or "not opened" in lowered:
        raise ValueError("reviewer integration visual reports a listed image that was not opened")
    missing = _missing_names(visual, screens)
    if missing:
        raise ValueError(
            "reviewer integration visual must name every listed screen; "
            f"missing: {', '.join(missing)}"
        )


def _require_demo_line(demo: str, scenarios: Collection[str]) -> None:
    if not demo:
        raise ValueError("reviewer integration demo must not be empty")
    missing = _missing_names(demo, scenarios)
    if missing:
        raise ValueError(
            "reviewer integration demo must name every listed scenario; "
            f"missing: {', '.join(missing)}"
        )


def _require_tour_line(tour: str, scenarios: Collection[str]) -> None:
    if not tour:
        raise ValueError("reviewer integration tour must not be empty")
    missing = _missing_names(tour, scenarios)
    if missing:
        raise ValueError(
            "reviewer integration tour must name every listed scenario; "
            f"missing: {', '.join(missing)}"
        )


def validate_reviewer_output(
    text: str,
    *,
    rule_names: Collection[str] | None = None,
    screens: Collection[str] | None = None,
    demos: Collection[str] | None = None,
    tours: Collection[str] | None = None,
    reported_defects: Collection[str] = (),
) -> ParsedReviewerOutput:
    """Require a complete, internally consistent host reviewer response.

    Raise `ReviewFormatError` when the response is not one. A visual review passes `screens`, possibly empty. It requires an `integration.visual`
    line that names each of them. A demonstration review passes `demos` and requires an
    `integration.demo` line that names each scenario ID. A tour review passes `tours` and
    requires an `integration.tour` line that names each scenario ID.
    """
    try:
        return _validated(text, rule_names, screens, demos, tours, reported_defects)
    except ValueError as error:
        raise ReviewFormatError(str(error)) from error


def _validated(
    text: str,
    rule_names: Collection[str] | None,
    screens: Collection[str] | None,
    demos: Collection[str] | None,
    tours: Collection[str] | None,
    reported_defects: Collection[str],
) -> ParsedReviewerOutput:
    raw = _plain_text(text)
    for section in ("verdict", "findings", "integration"):
        if len(re.findall(rf"(?im)^\s*{section}:\s*", raw)) != 1:
            raise ValueError(f"reviewer output must contain exactly one {section}: section")
    findings_match = _FINDINGS_BLOCK.search(raw)
    if findings_match is None:
        raise ValueError("reviewer output has a malformed findings section")
    findings_block = findings_match.group(1).strip()
    finding_markers = re.findall(r"(?m)^\s*-\s+task:\s*", findings_block)
    if findings_block not in {"", "[]", "-"} and not finding_markers:
        raise ValueError("reviewer findings must be an empty list or structured finding entries")
    parsed = parse_reviewer_output(raw, rule_names=rule_names)
    if len(finding_markers) != len(parsed["findings"]):
        raise ValueError("reviewer findings contain malformed entries")
    verdict = parsed["verdict"]
    if verdict not in {"PASS", "NEEDS_WORK"}:
        raise ValueError("reviewer output must contain verdict: PASS or NEEDS_WORK")
    integration_match = re.search(r"(?im)^\s*integration:\s*", raw)
    if integration_match is None:
        raise ValueError("reviewer output is missing integration section")
    integration = raw[integration_match.end() :]
    for field_name in ("interfaces", "assumptions", "invariants", "conflicts"):
        if len(re.findall(rf"(?im)^\s*{field_name}:\s*", integration)) != 1:
            raise ValueError(f"reviewer integration must contain exactly one {field_name}: field")
        if field_name != "conflicts" and not parsed["integration"][field_name].strip():
            raise ValueError(f"reviewer integration {field_name} must not be empty")
    visual_lines = len(re.findall(r"(?im)^[ \t]*visual:", integration))
    if visual_lines > 1 or (screens is not None and visual_lines != 1):
        raise ValueError("reviewer integration must contain exactly one visual: field")
    if screens is not None:
        _require_visual_line(parsed["integration"].get("visual", ""), screens)
    demo_lines = len(re.findall(r"(?im)^[ \t]*demo:", integration))
    if demo_lines > 1 or (demos is not None and demo_lines != 1):
        raise ValueError("reviewer integration must contain exactly one demo: field")
    if demos is not None:
        _require_demo_line(parsed["integration"].get("demo", ""), demos)
    tour_lines = len(re.findall(r"(?im)^[ \t]*tour:", integration))
    if tour_lines > 1 or (tours is not None and tour_lines != 1):
        raise ValueError("reviewer integration must contain exactly one tour: field")
    if tours is not None:
        _require_tour_line(parsed["integration"].get("tour", ""), tours)
    for finding in parsed["findings"]:
        if "blocking" not in finding:
            raise ValueError("reviewer findings must include blocking: true or false")
        if any(
            not finding[field].strip()
            for field in ("task", "kind", "expected", "observed", "severity")
        ):
            raise ValueError(
                "reviewer findings must include task, kind, expected, observed, and severity"
            )
        if finding["kind"] not in FIXABLE_FINDING_KINDS:
            raise ValueError(f"reviewer finding has unsupported kind: {finding['kind']}")
        if finding["severity"] not in REVIEWER_SEVERITIES:
            raise ValueError(f"reviewer finding has unsupported severity: {finding['severity']}")
        for entry in finding.get("locations") or []:
            _validate_location(entry)
        if _must_block(finding):
            finding["blocking"] = True
    if reported_defects and not any(finding.get("blocking") for finding in parsed["findings"]):
        raise ValueError(
            "reviewer must report a blocking finding for a reported UI defect: "
            + ", ".join(sorted(reported_defects))
        )
    parsed["verdict"] = derive_verdict(parsed["findings"])
    return _with_recorded_demotions(parsed, raw)


def render_reviewer_output(parsed: ParsedReviewerOutput) -> str:
    """Write a parsed reviewer result back to the canonical reviewer text."""
    lines = [f"verdict: {parsed['verdict']}"]
    lines.extend(f"demoted: {finding}" for finding in parsed["demoted"])
    findings = parsed["findings"]
    if not findings:
        lines.append("findings: []")
    else:
        lines.append("findings:")
        for finding in findings:
            lines.append(f"  - task: {finding['task']}")
            for key in ("kind", "expected", "observed", "severity"):
                lines.append(f"    {key}: {finding[key]}")
            if "blocking" in finding:
                lines.append(f"    blocking: {'true' if finding['blocking'] else 'false'}")
            for key in (*BASIS_FIELDS, "escape"):
                value = finding.get(key)
                if value:
                    lines.append(f"    {key}: {value}")
            if follow_up := finding.get("follow_up"):
                lines.append(f"    follow_up: {follow_up}")
            locations = finding.get("locations") or []
            if locations:
                lines.append(f"    locations: {', '.join(locations)}")
    integration = parsed["integration"]
    lines.append("integration:")
    for key in ("interfaces", "assumptions", "invariants", "conflicts"):
        lines.append(f"  {key}: {integration[key]}")
    if visual := integration.get("visual"):
        lines.append(f"  visual: {visual}")
    if demo := integration.get("demo"):
        lines.append(f"  demo: {demo}")
    if tour := integration.get("tour"):
        lines.append(f"  tour: {tour}")
    return "\n".join(lines) + "\n"


def verdict_to_result(verdict: str) -> str:
    normalized = (verdict or "").strip().upper().replace("-", "_")
    if normalized == "PASS":
        return "pass"
    return "fail"


def build_review_check_run_payload(
    *,
    criterion_id: str,
    phase_head: str,
    effort: str,
    phase: str,
    verdict: str,
) -> ReviewCheckRunPayload:
    """Parent-only payload for the phase-end review check-run."""
    return {
        "criterion_id": criterion_id,
        "revision": phase_head,
        "result": verdict_to_result(verdict),
        "effort": effort,
        "phase": phase,
        "method": "review",
        "signed_by": "",
        "evidence_kind": "review",
    }


def is_fixable_finding_kind(kind: str) -> bool:
    return (kind or "").strip() in FIXABLE_FINDING_KINDS


def is_advisory_finding(finding: Mapping[str, JsonValue]) -> bool:
    """True when the reviewer or the parser marked the finding non-blocking."""
    return finding.get("blocking") is False


def build_finding_payload(
    finding: Mapping[str, JsonValue],
    *,
    effort: str,
    phase_slug: str,
    fix_task_created: bool,
) -> FindingPayload:
    """Parent-only finding payload for one NEEDS_WORK item."""
    severity = str(finding.get("severity") or "").strip().lower()
    advisory = is_advisory_finding(finding)
    if advisory:
        needs = "none"
    elif severity == "judgment":
        needs = "human"
    elif fix_task_created:
        needs = "none"
    else:
        needs = "human"
    kind = str(finding.get("kind") or "finding")
    task = str(finding.get("task") or "phase")
    prefix = "advisory " if advisory else ""
    claim = f"{prefix}{kind} on {task}: {finding.get('expected') or ''}".strip()
    basis = str(finding.get("observed") or "")
    return {
        "claim": claim,
        "basis": basis,
        "invalidated_when": "fix lands and reviewer re-run passes, or human clears",
        "effort": effort,
        "phase": phase_slug,
        "needs": needs,
    }


@dataclass
class ReviewRouting:
    create_fix_flags: list[bool] = field(default_factory=list)
    fix_subjects: list[str] = field(default_factory=list)
    escalate: bool = False
    reopen_done: bool = False


def route_review_findings(
    findings: Sequence[Mapping[str, JsonValue]],
    *,
    fix_budget_remaining: int,
    reviewer_rerun_used: bool = False,
) -> ReviewRouting:
    """Decide which NEEDS_WORK items become fix tasks under the retry budget.

    Never reopens ``done`` work-items (``reopen_done`` is always False).
    Judgment severity does not create a fix task. Budget exhaustion escalates.
    """
    del reviewer_rerun_used  # reserved for callers; routing is budget-driven
    flags: list[bool] = []
    subjects: list[str] = []
    remaining = max(0, int(fix_budget_remaining))
    wanted_fixable = 0
    for finding in findings:
        kind = str(finding.get("kind") or "")
        severity = str(finding.get("severity") or "").strip().lower()
        task = str(finding.get("task") or "phase")
        fixable = (
            is_fixable_finding_kind(kind)
            and severity != "judgment"
            and not is_advisory_finding(finding)
        )
        if fixable:
            wanted_fixable += 1
        if fixable and remaining > 0:
            flags.append(True)
            subjects.append(f"fix-{task}-{kind}")
            remaining -= 1
        else:
            flags.append(False)
            subjects.append("")
    escalate = wanted_fixable > 0 and remaining == 0 and not any(flags)
    # Also escalate when some fixable items were skipped due to budget mid-batch.
    if wanted_fixable > sum(flags):
        escalate = True
    return ReviewRouting(
        create_fix_flags=flags,
        fix_subjects=subjects,
        escalate=escalate,
        reopen_done=False,
    )


def should_rerun_reviewer(*, fix_tasks_created: int, reviewer_rerun_used: bool) -> bool:
    """Re-run the reviewer once after fix tasks land; never a second re-run."""
    return bool(fix_tasks_created) and not reviewer_rerun_used


def integration_report_body(integration: Mapping[str, JsonValue]) -> str:
    """Fill integration-report required sections from reviewer integration."""
    return (
        "## Interfaces\n\n"
        f"{integration.get('interfaces') or ''}\n\n"
        "## Assumptions\n\n"
        f"{integration.get('assumptions') or ''}\n\n"
        "## Invariants\n\n"
        f"{integration.get('invariants') or ''}\n\n"
        "## Conflicts\n\n"
        f"{integration.get('conflicts') or ''}"
    )


# UI labels used by the status-tabs dogfood / similar dashboard tab work.
_UI_LABELS = (
    "Active",
    "Done",
    "Archived",
    "Waiting",
    "Blocked",
    "Ready",
    "Needs you",
    "All",
)
_UI_LABEL_RE = re.compile(r"\b(" + "|".join(re.escape(label) for label in _UI_LABELS) + r")\b")


def _ui_labels_in(text: str) -> list[str]:
    """Return unique UI labels in first-seen order."""
    seen: set[str] = set()
    ordered: list[str] = []
    for match in _UI_LABEL_RE.finditer(text or ""):
        label = match.group(1)
        if label not in seen:
            seen.add(label)
            ordered.append(label)
    return ordered


def grade_reviewer_inputs(
    *,
    records: Sequence[ReviewerRecord],
    phase_diff: str,
) -> GradedReviewerOutput:
    """Deterministic stub mirroring ``agents/reviewer.md`` spec-gap grading.

    When a work-item description promises UI labels that neither that task's
    acceptance criteria nor the phase diff cover, return NEEDS_WORK with a
    ``spec-gap`` finding. Builder self-grades in ``records`` are ignored.
    """
    allowed = filter_reviewer_records(records)
    accept_by_subject: dict[str, list[str]] = {}
    work_items: list[ReviewerRecord] = []
    for record in allowed:
        kind = _short_kind(str(record.get("record_type") or record.get("kind") or ""))
        subject = str(record.get("subject") or record.get("title") or "phase")
        if kind == "work-item":
            work_items.append(record)
        elif kind == "acceptance":
            text = " ".join(
                str(part)
                for part in (
                    record.get("criterion"),
                    record.get("body"),
                    record.get("text"),
                )
                if part
            )
            accept_by_subject.setdefault(subject, []).append(text)

    findings: list[ReviewerFinding] = []
    delivered_global = _ui_labels_in(phase_diff or "")
    for item in work_items:
        subject = str(item.get("subject") or item.get("title") or "phase")
        description = " ".join(
            str(part) for part in (item.get("body"), item.get("text"), item.get("title")) if part
        )
        promised = _ui_labels_in(description)
        if not promised:
            continue
        accept_text = " ".join(accept_by_subject.get(subject, []))
        covered = set(_ui_labels_in(accept_text)) | set(delivered_global)
        missing = [label for label in promised if label not in covered]
        if not missing:
            continue
        findings.append(
            {
                "task": subject,
                "kind": "spec-gap",
                "expected": ("Description lists " + ", ".join(promised) + " tabs/UI"),
                "observed": (
                    "Acceptance and diff only cover "
                    + (", ".join(label for label in promised if label in covered) or "(none)")
                    + f"; missing: {', '.join(missing)}"
                ),
                "severity": "major",
            }
        )

    if findings:
        return {
            "verdict": "NEEDS_WORK",
            "findings": findings,
            "integration": {
                "interfaces": "spec-gap detected between description and acceptance/diff",
                "assumptions": "UI labels extracted from work-item description text",
                "invariants": "builder self-grades excluded from grading inputs",
                "conflicts": "; ".join(f"{f['task']}: {f['observed']}" for f in findings),
            },
        }
    return {
        "verdict": "PASS",
        "findings": [],
        "integration": {
            "interfaces": "description UI covered by acceptance/diff",
            "assumptions": "UI labels extracted from work-item description text",
            "invariants": "builder self-grades excluded from grading inputs",
            "conflicts": "",
        },
    }

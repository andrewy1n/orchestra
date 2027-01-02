"""Judge repeat reviews against the prior findings and the repair diff."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Collection
from pathlib import Path, PurePosixPath

from orchestra.canon.check_run import read_check_run
from orchestra.canon.project import Project
from orchestra.conductor.verification.review import repeat_review
from orchestra.conductor.verification.review.reviewer import (
    ReviewerFinding,
    ReviewFormatError,
    derive_verdict,
    finding_fingerprint,
    location_lines,
    parse_recorded_review,
    render_reviewer_output,
    validate_reviewer_output,
)
from orchestra.config.project_config import load_project_config, load_review_rules
from orchestra.tools import Git
from orchestra.tuner.meta.diff import parse_hunks


def _opened_key(path: str, work: Path) -> str:
    return os.path.realpath(os.path.join(work, path))


def _require_opened_images(
    images: Collection[str], opened_paths: Collection[str], work: Path
) -> None:
    opened = {_opened_key(path, work) for path in opened_paths if "\0" not in path}
    missing = [image for image in images if _opened_key(image, work) not in opened]
    if missing:
        raise ReviewFormatError(
            f"reviewer opened_paths must include every listed image; missing: {', '.join(missing)}"
        )


def _repair_lines(work: Path, reviewed: str, head: str) -> dict[str, list[range]]:
    revisions = f"{reviewed}..{head}"
    result = Git(work).run(
        "-c",
        "core.quotepath=off",
        "diff",
        "-U0",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "--inter-hunk-context=0",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        revisions,
        "--",
    )
    if result.returncode:
        raise RuntimeError(f"cannot read the repair diff {revisions}: {result.stderr.strip()}")
    lines: dict[str, list[range]] = {}
    for hunk in parse_hunks(result.stdout):
        lines.setdefault(hunk.path, []).append(_head_lines(hunk.new_start, hunk.new_count))
    return lines


def _head_lines(start: int, count: int) -> range:
    """Head-side lines of a -U0 hunk; a pure deletion after line `start` covers both neighbours."""
    if count:
        return range(start, start + count)
    return range(max(start, 1), start + 2)


def _path_of(location: str) -> str:
    return PurePosixPath(location.rpartition(":")[0]).as_posix()


def _on_repair_line(location: str, lines: dict[str, list[range]]) -> bool:
    named = location_lines(location)
    return any(
        named.start < span.stop and span.start < named.stop
        for span in lines.get(_path_of(location), ())
    )


def _mentions_any(finding: ReviewerFinding, identifiers: Collection[str]) -> bool:
    fields = (
        finding["task"],
        finding["kind"],
        finding["expected"],
        finding["observed"],
        finding.get("requirement") or "",
        finding.get("trigger") or "",
        finding.get("consequence") or "",
        " ".join(finding.get("locations") or []),
    )
    text = "\n".join(fields)
    return any(identifier in text for identifier in identifiers)


def judge_review(
    project: Project,
    work: Path,
    phase: str,
    head: str,
    text: str,
    *,
    since: str | None = None,
    delta_only: bool = False,
    screens: Collection[str] | None = None,
    demos: Collection[str] | None = None,
    tours: Collection[str] | None = None,
    reported_defects: Collection[str] = (),
    images: Collection[str] | None = None,
    opened_paths: Collection[str] | None = None,
) -> tuple[str, dict[str, ReviewerFinding]]:
    """Validate a review; a new finding outside the repair diff becomes a follow-up.

    With `delta_only`, the changes after the passing review at `since` count as a repair diff.
    """
    rules = load_review_rules(work, load_project_config(work).review.rules)
    parsed = validate_reviewer_output(
        text,
        rule_names=rules,
        screens=screens,
        demos=demos,
        tours=tours,
        reported_defects=reported_defects,
    )
    if images:
        _require_opened_images(images, opened_paths or (), work)
    prior = repeat_review.scoped_prior_review(project, work, phase, since, head=head)
    if prior is not None:
        reviewed = read_check_run(prior).revision
    elif since is not None and delta_only:
        reviewed = since
    else:
        return render_reviewer_output(parsed), {}

    lines = _repair_lines(work, reviewed, head)
    callers = set(repeat_review.repair_callers(work, reviewed, head))
    prior_fingerprints = {
        finding_fingerprint(finding)
        for finding in (
            parse_recorded_review(prior.get("body") or "")["findings"] if prior is not None else ()
        )
        if finding.get("blocking")
    }
    follow_ups: dict[str, ReviewerFinding] = {}
    blocking_findings = [finding for finding in parsed["findings"] if finding.get("blocking")]
    defect_findings = {
        id(finding)
        for finding in blocking_findings
        if reported_defects
        and (
            _mentions_any(finding, reported_defects)
            or finding["kind"] == "visual-defect"
            or len(blocking_findings) == 1
        )
    }
    for finding in parsed["findings"]:
        if not finding.get("blocking"):
            continue
        if id(finding) in defect_findings:
            continue
        fingerprint = finding_fingerprint(finding)
        locations = finding.get("locations", [])
        if (
            fingerprint in prior_fingerprints
            or any(_on_repair_line(location, lines) for location in locations)
            or any(_path_of(location) in callers for location in locations)
        ):
            continue
        digest = hashlib.sha256(f"{phase}\0{fingerprint}".encode()).hexdigest()[:32]
        finding["blocking"] = False
        subject = f"review-follow-up-{digest}"
        finding["follow_up"] = subject
        follow_ups.setdefault(subject, finding)
    parsed["verdict"] = derive_verdict(parsed["findings"])
    return render_reviewer_output(parsed), follow_ups

"""Judge repeat reviews against the prior findings and the repair diff."""

from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath

from orchestra.canon.check_run import read_check_run
from orchestra.canon.project import Project
from orchestra.conductor.verification.review import repeat_review
from orchestra.conductor.verification.review.reviewer import (
    ReviewerFinding,
    derive_verdict,
    finding_fingerprint,
    parse_reviewer_output,
    render_reviewer_output,
    validate_reviewer_output,
)
from orchestra.tools import Git
from orchestra.tuner.meta.diff import parse_hunks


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
        end = hunk.new_start + max(hunk.new_count, 1)
        lines.setdefault(hunk.path, []).append(range(hunk.new_start, end))
    return lines


def _on_repair_line(location: str, lines: dict[str, list[range]]) -> bool:
    path, _, line = location.rpartition(":")
    return any(int(line) in span for span in lines.get(PurePosixPath(path).as_posix(), ()))


def judge_review(
    project: Project,
    work: Path,
    phase: str,
    head: str,
    text: str,
    *,
    since: str | None = None,
) -> tuple[str, dict[str, ReviewerFinding]]:
    prior = repeat_review.scoped_prior_review(project, work, phase, since, head=head)
    if prior is None:
        return text, {}

    parsed = validate_reviewer_output(text)
    lines = _repair_lines(work, read_check_run(prior).revision, head)
    prior_fingerprints = {
        finding_fingerprint(finding)
        for finding in parse_reviewer_output(prior.get("body") or "", require_locations=False)[
            "findings"
        ]
        if finding.get("blocking")
    }
    follow_ups: dict[str, ReviewerFinding] = {}
    for finding in parsed["findings"]:
        if not finding.get("blocking"):
            continue
        fingerprint = finding_fingerprint(finding)
        if fingerprint in prior_fingerprints or any(
            _on_repair_line(location, lines) for location in finding.get("locations", [])
        ):
            continue
        digest = hashlib.sha256(f"{phase}\0{fingerprint}".encode()).hexdigest()[:32]
        finding["blocking"] = False
        subject = f"review-follow-up-{digest}"
        finding["follow_up"] = subject
        follow_ups.setdefault(subject, finding)
    parsed["verdict"] = derive_verdict(parsed["findings"])
    return render_reviewer_output(parsed), follow_ups

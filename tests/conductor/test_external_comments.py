"""External comments in the proof packet and the pull request body."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from canon_support import create
from test_gate_and_draft_land import EFFORT, PHASE, _seed_blueprint_phase

from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.canon.types import Record
from orchestra.conductor.landing.external_comments import (
    _class_name,
    external_comment_reason,
    repair_commit_for,
    replace_external_comments,
)
from orchestra.conductor.landing.proof import render_proof_body
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.score.planning.phase import read_phase
from orchestra.tuner.evidence.records import read_finding

FIX_URL = "https://github.com/o/r/pull/7#discussion_r9"
OPEN_FIX_URL = "https://github.com/o/r/pull/7#discussion_r1"
DECLINE_URL = "https://github.com/o/r/pull/7#issuecomment-4"
ESCALATE_URL = "https://github.com/o/r/pull/7#pullrequestreview-12"
OTHER_PHASE_URL = "https://github.com/o/r/pull/8#discussion_r8"
UNRELATED_URL = "https://example.test/not-a-comment"
LANDED = "3f2a91c3f2a91c3f2a91c3f2a91c3f2a91c3f2a9"
EARLIER = "1111111111111111111111111111111111111111"


def _comment(
    project: Project,
    comment_id: str,
    state: str,
    url: str,
    *,
    phase: str = PHASE,
    note: str | None = None,
) -> str:
    fingerprint = f"comment:{comment_id}:hash"
    payload: dict[str, object] = {
        "claim": f"comment {comment_id}",
        "needs": "human" if state == "disputed" else "none",
        "basis": url,
        "invalidated_when": "the comment body changes",
        "phase": phase,
        "effort": EFFORT,
    }
    if note is not None:
        payload["resolution_note"] = note
    record = create(project, "tuner:finding", fingerprint, payload)
    if state != "asserted":
        project.update(record["id"], transition=state)
    return fingerprint


def _repair(project: Project, round_number: int, commit: str, addressed: str) -> None:
    create(
        project,
        "conductor:repair-pass",
        f"{PHASE}-r{round_number}",
        {
            "phase": PHASE,
            "effort": EFFORT,
            "round": round_number,
            "base_revision": "abc",
            "result_revision": commit,
            "lanes": ["lane-1"],
            "commits": [commit],
            "failure_fingerprints": [addressed],
            "addressed": [addressed],
            "outcome": "repaired",
        },
        "## Summary\n\nAddressed the comment.\n",
    )


def test_replacing_the_external_section_keeps_the_rest_of_the_body() -> None:
    body = (
        "## What this PR is for\n\nShip the gate.\n\n"
        "## External comments\n\n"
        "<!-- orchestra:external -->\n"
        "- https://example.test/old — fix — `deadbeef`\n"
        "<!-- orchestra:external-end -->\n\n"
        "## Stabilize Log\n\n- **Round 1 (repaired)** — lanes: `lane-1`\n"
    )
    section = (
        "## External comments\n\n"
        "<!-- orchestra:external -->\n"
        "- https://example.test/new — decline — out of scope\n"
        "<!-- orchestra:external-end -->"
    )

    updated = replace_external_comments(body, section)

    assert updated.startswith("## What this PR is for\n\nShip the gate.")
    assert "## Stabilize Log\n\n- **Round 1 (repaired)** — lanes: `lane-1`" in updated
    assert "https://example.test/old" not in updated
    assert "- https://example.test/new — decline — out of scope" in updated
    assert updated.count("<!-- orchestra:external -->") == 1
    assert updated.count("## External comments") == 1


def test_a_body_without_the_section_gains_it_at_the_end() -> None:
    section = (
        "## External comments\n\n"
        "<!-- orchestra:external -->\n"
        "- https://example.test/new — decline — out of scope\n"
        "<!-- orchestra:external-end -->"
    )

    updated = replace_external_comments("## What this PR is for\n\nShip the gate.\n", section)

    assert updated.startswith("## What this PR is for\n\nShip the gate.\n\n## External comments\n")
    assert updated.rstrip().endswith("<!-- orchestra:external-end -->")
    assert "- https://example.test/new — decline — out of scope" in updated


def test_comment_reasons_and_empty_sections_follow_the_record(tmp_path: Path) -> None:
    project, _root, _worktree, _head = _seed_blueprint_phase(tmp_path)
    marker = "<!-- orchestra:reply finding=comment:1:hash -->"
    fingerprint = _comment(project, "1", "refuted", DECLINE_URL, note=marker)
    create(
        project,
        "conductor:repair-pass",
        f"{PHASE}-r1",
        {
            "phase": PHASE,
            "effort": EFFORT,
            "round": 1,
            "base_revision": "abc",
            "result_revision": EARLIER,
            "lanes": ["lane-1"],
            "commits": [],
            "failure_fingerprints": [f"finding:{fingerprint}"],
            "addressed": [f"finding:{fingerprint}"],
            "outcome": "repaired",
        },
        "## Summary\n\nA different comment.\n",
    )
    create(
        project,
        "conductor:repair-pass",
        f"{PHASE}-r2",
        {
            "phase": PHASE,
            "effort": EFFORT,
            "round": 2,
            "base_revision": "abc",
            "result_revision": LANDED,
            "lanes": ["lane-1"],
            "commits": [],
            "failure_fingerprints": ["finding:other"],
            "addressed": ["finding:other"],
            "outcome": "repaired",
        },
        "## Summary\n\nNo commit list.\n",
    )
    finding = read_finding(project.resolve("tuner:finding", fingerprint))
    passes = phase_repair_passes(project.records(), PHASE)

    assert external_comment_reason(finding) == ""
    assert repair_commit_for(passes, fingerprint) == EARLIER
    section = "plain section without markers"
    assert replace_external_comments("kept\n", "  ") == "kept\n"
    assert replace_external_comments("", section) == f"{section}\n"
    assert replace_external_comments("kept\n", section).endswith(f"\n\n{section}\n")
    unknown: Record = {**finding.record}
    unknown["lifecycle_state"] = "open"
    with pytest.raises(ValueError, match="which has no class"):
        _class_name(read_finding(unknown))


def test_proof_packet_lists_each_external_comment_with_its_class_and_commit_or_reason(
    tmp_path: Path,
) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path)
    create(
        project,
        "score:phase",
        "other-phase",
        {"title": "Other", "ordinal": 2, "effort": EFFORT},
    )
    _comment(project, "1", "asserted", OPEN_FIX_URL)
    _comment(
        project,
        "4",
        "refuted",
        DECLINE_URL,
        note=(
            "<!-- orchestra:reply finding=comment:4:hash -->\n"
            "Not changed: contradicts the blueprint"
        ),
    )
    fixed = _comment(
        project,
        "9",
        "supported",
        FIX_URL,
        note="Not changed: this reason must not replace the commit",
    )
    _comment(
        project,
        "12",
        "disputed",
        ESCALATE_URL,
        note="Needs your decision: the fix would change the contract",
    )
    _comment(project, "8", "refuted", OTHER_PHASE_URL, phase="other-phase", note="elsewhere")
    create(
        project,
        "tuner:finding",
        "check:lint",
        {
            "claim": "lint failed",
            "needs": "none",
            "basis": UNRELATED_URL,
            "invalidated_when": "lint passes",
            "phase": PHASE,
            "effort": EFFORT,
        },
    )
    _repair(project, 1, EARLIER, f"finding:{fixed}")
    _repair(project, 2, LANDED, f"finding:{fixed}")

    body = render_proof_body(
        project.records(),
        worktree,
        read_phase(project.resolve("score:phase", PHASE)),
        store=project.project_root,
        head=head,
        base="main",
        missing=(),
        deviations=(),
    )

    sections = body_sections(body)
    assert list(sections) == [
        "Summary",
        "Verified (Block)",
        "Surface (Human Eyes)",
        "Advisory",
        "External comments",
        "Diff",
    ]
    section = sections["External comments"]
    assert section.count("<!-- orchestra:external finding=comment:") == 4
    assert re.sub(r" <!-- orchestra:external finding=[^>]+ -->", "", section) == (
        "<!-- orchestra:external -->\n"
        f"- {OPEN_FIX_URL} — fix\n"
        f"- {DECLINE_URL} — decline — contradicts the blueprint\n"
        f"- {FIX_URL} — fix — `{LANDED}`\n"
        f"- {ESCALATE_URL} — escalate — the fix would change the contract\n"
        "<!-- orchestra:external-end -->"
    )
    assert OTHER_PHASE_URL not in body
    assert UNRELATED_URL not in body
    assert EARLIER not in body
    assert "comment 9" not in body
    assert "this reason must not replace the commit" not in body

from __future__ import annotations

import hashlib

import pytest

from orchestra.conductor.verification.review import reviewer

BASIS = {
    "requirement": "keep records",
    "trigger": "open a saved record",
    "consequence": "the record disappears",
    "locations": "records.py:42",
    "escape": "the existing checks only create records",
}


def _review(
    kind: str, fields: tuple[str, ...], *, blank: str | None = None
) -> reviewer.ParsedReviewerOutput:
    basis = "".join(f"    {field}: {'' if field == blank else BASIS[field]}\n" for field in fields)
    return reviewer.validate_reviewer_output(
        f"""verdict: NEEDS_WORK
findings:
  - task: phase
    kind: {kind}
    blocking: true
    severity: major
    expected: The record remains available
    observed: The record disappears
{basis}integration:
  interfaces: storage
  assumptions: saved record exists
  invariants: checked record retention
  conflicts:
""",
        rule_names={"keep records"},
    )


@pytest.mark.parametrize(
    ("kind", "fields"),
    [
        (kind, ("trigger", "consequence", "locations"))
        for kind in ("behavior-bug", "data-loss", "visual-defect")
    ]
    + [
        (kind, ("requirement", "trigger", "consequence", "locations"))
        for kind in ("spec-gap", "invariant-violation", "repo-rule")
    ]
    + [("missing-test", tuple(BASIS))],
)
def test_blocking_kinds_require_their_full_basis(kind: str, fields: tuple[str, ...]) -> None:
    complete = _review(kind, fields)
    assert complete["verdict"] == "NEEDS_WORK"
    assert complete["demoted"] == []
    for missing in fields:
        for incomplete in (
            _review(kind, tuple(field for field in fields if field != missing)),
            _review(kind, fields, blank=missing),
        ):
            assert incomplete["verdict"] == "PASS", missing
            assert incomplete["findings"][0].get("blocking") is False
            assert incomplete["demoted"] == [f"phase:{kind}"]


def test_fingerprint_uses_file_paths_when_requirement_is_absent() -> None:
    (finding,) = _review("behavior-bug", ("trigger", "consequence", "locations"))["findings"]
    assert "requirement" not in finding
    fingerprint = reviewer.finding_fingerprint
    assert fingerprint(finding) != fingerprint({**finding, "locations": ["other.py:42"]})
    assert fingerprint({**finding, "locations": ["other.py:42", "records.py:1"]}) == fingerprint(
        {**finding, "locations": ["records.py:2", "other.py:3", "records.py:4"]}
    )
    old = hashlib.sha256(b"phase\0behavior-bug\0R1").hexdigest()[:12]
    assert fingerprint({**finding, "requirement": "R1"}) == old


def _advisory(kind: str, severity: str = "major", *, omit: str = "", extra: str = "") -> str:
    fields = ("requirement", "trigger", "consequence", "locations")
    basis = "".join(f"    {name}: {BASIS[name]}\n" for name in fields if name != omit)
    return f"""verdict: PASS
findings:
  - task: phase
    kind: {kind}
    blocking: false
    severity: {severity}
    expected: The record remains available
    observed: The record disappears
{basis}{extra}integration:
  interfaces: storage
  assumptions: saved record exists
  invariants: checked record retention
  conflicts:
"""


@pytest.mark.parametrize("kind", ["behavior-bug", "data-loss", "visual-defect"])
@pytest.mark.parametrize("severity", ["blocker", "major", "judgment"])
def test_a_proven_defect_blocks_when_the_reviewer_marks_it_advisory(
    kind: str, severity: str
) -> None:
    parsed = reviewer.validate_reviewer_output(_advisory(kind, severity, omit="requirement"))
    assert parsed["verdict"] == "NEEDS_WORK"
    assert parsed["findings"][0].get("blocking") is True


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(_advisory("behavior-bug", "minor"), id="minor"),
        pytest.param(_advisory("behavior-bug", omit="trigger"), id="no-trigger"),
        pytest.param(_advisory("behavior-bug", omit="consequence"), id="no-consequence"),
        pytest.param(_advisory("behavior-bug", omit="locations"), id="no-locations"),
        pytest.param(_advisory("spec-gap"), id="contract-kind"),
    ],
)
def test_other_advisory_findings_stay_advisory(text: str) -> None:
    parsed = reviewer.validate_reviewer_output(text)
    assert parsed["verdict"] == "PASS"
    assert parsed["findings"][0].get("blocking") is False


def test_a_late_finding_stays_a_follow_up_when_the_review_is_recorded() -> None:
    text = _advisory("behavior-bug", extra="    follow_up: review-follow-up-1\n")
    parsed, canonical = reviewer.canonical_review(text)
    assert parsed["verdict"] == "PASS"
    assert reviewer.canonical_review(canonical)[1] == canonical


def test_an_old_recorded_review_keeps_its_verdict() -> None:
    assert reviewer.parse_recorded_review(_advisory("behavior-bug"))["verdict"] == "PASS"

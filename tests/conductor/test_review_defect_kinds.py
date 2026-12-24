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

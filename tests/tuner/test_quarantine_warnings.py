from __future__ import annotations

import subprocess
from datetime import date
from pathlib import Path

import pytest

from orchestra.canon.types import JsonObject, Record
from orchestra.tuner.evidence.quarantine import QUARANTINE_TYPE, active_quarantines

DAY = date(2030, 6, 15)


def _record(**changed: str) -> Record:
    payload: JsonObject = {
        "check": "lint",
        "reason": "outage",
        "approver": "ada",
        "expires": "2999-01-01",
        "signed_by": "ada",
        "signature": "not-a-signature",
        **changed,
    }
    return {
        "id": "rec-held",
        "record_type": QUARANTINE_TYPE,
        "subject": "lint",
        "payload": payload,
        "lifecycle_state": "active",
        "relationships": {},
        "revision": "sha256:test",
        "recorded_at": "2026-01-01T00:00:00+00:00",
        "body": "",
    }


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("approver", " "),
        ("signed_by", "mallory"),
        ("reason", ""),
        ("expires", "soon"),
        ("check", ""),
        ("signature", ""),
    ],
)
def test_disqualified_quarantine_warns_with_record_and_field(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], field: str, value: str
) -> None:
    assert active_quarantines([_record(**{field: value})], DAY, tmp_path) == frozenset()
    warning = capsys.readouterr().err
    assert "rec-held" in warning
    assert field in warning


def test_unverified_signature_warns_with_the_record(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, capture_output=True)
    assert active_quarantines([_record()], DAY, tmp_path) == frozenset()
    warning = capsys.readouterr().err
    assert "rec-held" in warning
    assert "signature" in warning


def test_expired_quarantine_is_dropped_quietly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert active_quarantines([_record(expires="2000-01-01")], DAY, tmp_path) == frozenset()
    assert capsys.readouterr().err == ""

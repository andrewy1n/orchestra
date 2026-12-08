"""Dashboard phase detail surfaces proof-packet Look/Attention; not Needs-you."""

from __future__ import annotations

from orchestra.conductor.phases.progress.attention import NEEDS_ORDER
from orchestra.views.read import snapshot as snapshot_mod


def test_proof_not_a_needs_you_kind():
    assert "proof" not in NEEDS_ORDER
    assert "proof-packet" not in NEEDS_ORDER


def test_full_types_include_proof_packet():
    assert "conductor:proof-packet" in snapshot_mod.FULL_TYPES

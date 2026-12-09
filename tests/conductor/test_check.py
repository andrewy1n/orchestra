"""Unit tests for check execution policy (`orchestra.conductor.verification.policy`)."""

from __future__ import annotations

from orchestra.conductor.verification.policy import (
    dirty_pass_decision,
    manual_refuse_message,
    map_process_outcome,
)


def test_map_process_outcome_pass_fail_blocked() -> None:
    assert map_process_outcome(exit_code=0) == "pass"
    assert map_process_outcome(exit_code=1) == "fail"
    assert map_process_outcome(exit_code=None, timed_out=True) == "blocked"
    assert map_process_outcome(exit_code=None, missing=True) == "blocked"
    assert map_process_outcome(exit_code=127, missing=True) == "blocked"


def test_dirty_pass_policy_refuses_without_allow() -> None:
    decision = dirty_pass_decision(
        dirty=True,
        result="pass",
        head="abc123",
        diff_sha256="deadbeef",
        allow_dirty=False,
    )
    assert decision.refuse is True
    assert "Commit first" in decision.refuse_message


def test_dirty_pass_policy_allow_dirty_records_dirty_revision() -> None:
    decision = dirty_pass_decision(
        dirty=True,
        result="pass",
        head="abc123",
        diff_sha256="deadbeef",
        allow_dirty=True,
    )
    assert decision.refuse is False
    assert decision.revision == "dirty"
    assert decision.diff_sha256 == "deadbeef"


def test_dirty_fail_may_be_dirty_without_override() -> None:
    decision = dirty_pass_decision(
        dirty=True,
        result="fail",
        head="abc123",
        diff_sha256="diffhash",
        allow_dirty=False,
    )
    assert decision.refuse is False
    assert decision.revision == "dirty"
    assert decision.diff_sha256 == "diffhash"


def test_clean_tree_uses_head_revision() -> None:
    decision = dirty_pass_decision(
        dirty=False,
        result="pass",
        head="abc123",
        diff_sha256=None,
        allow_dirty=False,
    )
    assert decision.revision == "abc123"
    assert decision.diff_sha256 is None


def test_manual_refuse_message_mentions_sign_off() -> None:
    text = manual_refuse_message()
    assert "manual" in text.lower()
    assert "signed_by" in text

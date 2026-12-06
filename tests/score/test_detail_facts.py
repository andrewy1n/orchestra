from __future__ import annotations

from orchestra.score.workflow.continuity import question_answer_operation


def test_question_answer_operation_carries_note_as_answer() -> None:
    assert question_answer_operation("score:continuity-question", "q1", "r9", "yes") == {
        "op": "update",
        "type": "score:continuity-question",
        "id": "q1",
        "transition": "answered",
        "expected_revision": "r9",
        "payload": {"answer": "yes"},
    }


def test_question_answer_operation_omits_payload_without_note() -> None:
    operation = question_answer_operation("score:continuity-question", "q1", "r9", None)
    assert "payload" not in operation

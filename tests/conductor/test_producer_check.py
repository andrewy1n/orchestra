from __future__ import annotations

import pytest

from orchestra.conductor.briefs.producer_check import ProducerGapError, check_producers
from orchestra.conductor.briefs.producers import step_producers
from orchestra.conductor.briefs.render import STEP_TABLE
from orchestra.conductor.phases.progress.gate_inputs import GATE_INPUTS, GateInput
from orchestra.conductor.phases.progress.phase_progress import STAGES


def _message(gates: dict[str, GateInput], producers: dict[str, frozenset[str]]) -> str:
    with pytest.raises(ProducerGapError) as raised:
        check_producers(gates, producers)
    return str(raised.value)


def test_gate_without_any_producer_fails() -> None:
    gates = {"landing": GateInput("land", frozenset({"conductor:landing"}))}

    with pytest.raises(ProducerGapError):
        check_producers(gates, {"spec": frozenset({"score:phase"})})


def test_gate_with_only_later_producer_fails() -> None:
    gates = {"plan": GateInput("tasks", frozenset({"score:work-item"}))}

    with pytest.raises(ProducerGapError):
        check_producers(gates, {"execute": frozenset({"score:work-item"})})


def test_gate_with_producer_in_own_or_earlier_step_passes() -> None:
    gates = {"plan": GateInput("tasks", frozenset({"score:phase", "score:work-item"}))}
    producers = {"spec": frozenset({"score:phase"}), "tasks": frozenset({"score:work-item"})}

    check_producers(gates, producers)


def test_stage_without_brief_step_has_no_producers() -> None:
    gates = {"branch": GateInput("close", frozenset({"conductor:landing"}))}

    assert "close" not in STEP_TABLE
    with pytest.raises(ProducerGapError):
        check_producers(gates, {"close": frozenset(), "land": frozenset()})


def test_step_order_follows_stages_not_producer_mapping_order() -> None:
    gates = {"tasks": GateInput("execute", frozenset({"score:work-item"}))}
    producers = {"verify": frozenset({"score:work-item"}), "spec": frozenset()}

    with pytest.raises(ProducerGapError):
        check_producers(gates, producers)


def test_error_names_the_gate() -> None:
    gates = {"landing": GateInput("land", frozenset({"conductor:landing"}))}

    assert "landing" in _message(gates, {})


def test_error_names_the_record_type() -> None:
    gates = {"landing": GateInput("land", frozenset({"conductor:landing"}))}

    assert "conductor:landing" in _message(gates, {})


def test_error_lists_every_failure() -> None:
    gates = {
        "plan": GateInput("tasks", frozenset({"score:work-item"})),
        "landing": GateInput("land", frozenset({"conductor:landing"})),
    }
    message = _message(gates, {})

    assert "plan" in message and "score:work-item" in message
    assert "landing" in message and "conductor:landing" in message


def test_tree_has_producers() -> None:
    producers = {step: step_producers(step) for step in STAGES}

    check_producers(GATE_INPUTS, producers)

from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.conductor.briefs.producer_check import (
    ProducerGapError,
    check_producers,
    check_tree_producers,
)
from orchestra.conductor.briefs.producers import StageProducers
from orchestra.conductor.briefs.render import STEP_TABLE, BriefContext, Section
from orchestra.conductor.phases.progress.gate_inputs import GATE_INPUTS, GateInput


def _staged(producers: dict[str, frozenset[str]]) -> dict[str, StageProducers]:
    return {step: ((None, types),) for step, types in producers.items()}


def _message(gates: dict[str, GateInput], producers: dict[str, frozenset[str]]) -> str:
    with pytest.raises(ProducerGapError) as raised:
        check_producers(gates, _staged(producers))
    return str(raised.value)


def test_gate_without_any_producer_fails() -> None:
    gates = {"landing": GateInput("land", frozenset({"conductor:landing"}))}

    with pytest.raises(ProducerGapError):
        check_producers(gates, _staged({"spec": frozenset({"score:phase"})}))


def test_gate_with_only_later_producer_fails() -> None:
    gates = {"plan": GateInput("tasks", frozenset({"score:work-item"}))}

    with pytest.raises(ProducerGapError):
        check_producers(gates, _staged({"execute": frozenset({"score:work-item"})}))


def test_gate_with_producer_in_own_or_earlier_step_passes() -> None:
    gates = {"plan": GateInput("tasks", frozenset({"score:phase", "score:work-item"}))}
    producers = {"spec": frozenset({"score:phase"}), "tasks": frozenset({"score:work-item"})}

    check_producers(gates, _staged(producers))


def test_stage_without_brief_step_has_no_producers() -> None:
    gates = {"branch": GateInput("close", frozenset({"conductor:landing"}))}

    assert "close" not in STEP_TABLE
    with pytest.raises(ProducerGapError):
        check_producers(gates, _staged({"close": frozenset(), "land": frozenset()}))


def test_step_order_follows_stages_not_producer_mapping_order() -> None:
    gates = {"tasks": GateInput("execute", frozenset({"score:work-item"}))}
    producers = {"verify": frozenset({"score:work-item"}), "spec": frozenset()}

    with pytest.raises(ProducerGapError):
        check_producers(gates, _staged(producers))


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
    check_tree_producers(GATE_INPUTS)


def _seed_tree(tmp_path: Path, sections: dict[str, str]) -> Path:
    for name, record_type in sections.items():
        body = f"```bash\ncanon create --type {record_type} --body x\n```\n"
        (tmp_path / f"{name}.md").write_text(body, encoding="utf-8")
    return tmp_path


def _github_pr_only(ctx: BriefContext) -> bool:
    return ctx.adapter == "github-pr"


def _tree_message(
    gates: dict[str, GateInput],
    table: dict[str, tuple[Section, ...]],
    source: Path,
    adapters: tuple[str, ...] = ("github-pr", "local"),
) -> str:
    with pytest.raises(ProducerGapError) as raised:
        check_tree_producers(gates, adapters=adapters, table=table, source=source)
    return str(raised.value)


def test_later_substage_producer_fails_substage_and_adapter(tmp_path: Path) -> None:
    source = _seed_tree(tmp_path, {"early": "score:phase", "late": "tuner:check-run"})
    table = {"verify": (Section("early", stage="analyze"), Section("late", stage="suite"))}
    gates = {"acceptances": GateInput("verify", frozenset({"tuner:check-run"}), "analyze")}

    message = _tree_message(gates, table, source)

    assert "acceptances" in message
    assert "tuner:check-run" in message
    assert "analyze" in message
    assert "suite" in message


def test_in_order_substage_producer_passes_substage_and_adapter(tmp_path: Path) -> None:
    source = _seed_tree(tmp_path, {"early": "tuner:check-run", "late": "score:phase"})
    table = {"verify": (Section("early", stage="analyze"), Section("late", stage="suite"))}
    gates = {"acceptances": GateInput("verify", frozenset({"tuner:check-run"}), "suite")}

    check_tree_producers(gates, adapters=("github-pr", "local"), table=table, source=source)


def test_same_substage_producer_passes_substage_and_adapter(tmp_path: Path) -> None:
    source = _seed_tree(tmp_path, {"only": "tuner:check-run"})
    table = {"verify": (Section("only", stage="analyze"),)}
    gates = {"acceptances": GateInput("verify", frozenset({"tuner:check-run"}), "analyze")}

    check_tree_producers(gates, adapters=("github-pr",), table=table, source=source)


def test_adapter_only_producer_fails_substage_and_adapter(tmp_path: Path) -> None:
    source = _seed_tree(tmp_path, {"base": "score:phase", "pr": "conductor:landing"})
    table = {
        "land": (
            Section("base", stage="land"),
            Section("pr", stage="repair-ci", when=_github_pr_only),
        )
    }
    gates = {"landing": GateInput("land", frozenset({"conductor:landing"}), "repair-ci")}

    message = _tree_message(gates, table, source)

    assert "landing" in message
    assert "conductor:landing" in message
    assert "repair-ci" in message
    assert "local" in message


def test_adapter_only_producer_passes_when_every_adapter_matches_substage_and_adapter(
    tmp_path: Path,
) -> None:
    source = _seed_tree(tmp_path, {"base": "score:phase", "pr": "conductor:landing"})
    table = {
        "land": (
            Section("base", stage="land"),
            Section("pr", stage="repair-ci", when=_github_pr_only),
        )
    }
    gates = {"landing": GateInput("land", frozenset({"conductor:landing"}), "repair-ci")}

    check_tree_producers(gates, adapters=("github-pr",), table=table, source=source)

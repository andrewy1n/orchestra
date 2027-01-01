import pytest

from orchestra.score.planning.blueprint import (
    DemoSpec,
    TourScenario,
    TourSpec,
    blueprint_demonstrations,
    blueprint_tour,
)
from orchestra.score.planning.contract_rules import RepoFacts, contract_rule_problems

_VALID = "- Probe: `probe.py`\n- `first_case`: First result"
_FACTS = RepoFacts("main", "abc", frozenset(), frozenset(), ())


def _contract(text: str) -> str:
    return f"### Demonstrations\n{text}\n### Non-goals\nnone"


def _body(contract: str, touchpoints: str = "") -> str:
    return f"## Contract\n{contract}\n## Implementation Plan\n### Touchpoints\n{touchpoints}"


def test_blueprint_demonstrations_parses_and_validates_valid_spec() -> None:
    contract = _contract(_VALID)
    assert blueprint_demonstrations(contract) == DemoSpec(
        "probe.py", (("first_case", "First result"),)
    )
    assert contract_rule_problems(_body(contract, "- new `probe.py`"), _FACTS) == []
    existing = RepoFacts("main", "abc", frozenset({"probe.py"}), frozenset(), ())
    assert contract_rule_problems(_body(contract), existing) == []
    for optional in ("", _contract("none")):
        assert blueprint_demonstrations(optional) is None
        assert contract_rule_problems(_body(optional), _FACTS) == []


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("- `id`: Description", "exactly one Probe"),
        (_VALID + "\n- Probe: `other.py`", "exactly one Probe"),
        (_VALID.replace("probe.py", "/probe.py"), "repo-relative"),
        (_VALID.replace("probe.py", "dir/../probe.py"), "repo-relative"),
        (_VALID.replace("probe.py", "dir\\probe.py"), "repo-relative"),
        (_VALID.replace("probe.py", "probe.sh"), "repo-relative"),
        (_VALID.replace("first_case", "First case"), "invalid Probe or scenario"),
        (_VALID + "\n- `first_case`: Duplicate", "duplicate scenario"),
        (_VALID.splitlines()[0], "1 to 20 scenarios"),
        (_VALID + "".join(f"\n- `id{i}`: Extra" for i in range(20)), "1 to 20 scenarios"),
    ],
)
def test_blueprint_demonstrations_rejects_malformed_specs(text: str, message: str) -> None:
    contract = _contract(text)
    with pytest.raises(ValueError, match=message):
        blueprint_demonstrations(contract)
    assert any(message in problem for problem in contract_rule_problems(_body(contract), _FACTS))


def test_blueprint_demonstrations_requires_probe_reference() -> None:
    problems = contract_rule_problems(_body(_contract(_VALID)), _FACTS)
    assert problems == [
        "blueprint: ### Demonstrations Probe 'probe.py' must be in Touchpoints or at merge base"
    ]


_UI = "- UI `first`: First screen\n- UI new `second`: New screen\n"
_UI_TOUR = TourSpec(
    (
        TourScenario("first", "First screen", False),
        TourScenario("second", "New screen", True),
    )
)


def test_blueprint_tour_parses_ui_scenarios_in_order() -> None:
    contract = _contract(_UI)
    tour = blueprint_tour(contract)
    assert tour == _UI_TOUR
    assert tour is not None
    assert tour.scenarios == (
        ("first", "First screen", False),
        ("second", "New screen", True),
    )
    assert blueprint_demonstrations(contract) is None
    assert contract_rule_problems(_body(contract), _FACTS) == []
    assert blueprint_tour(_contract("none: no visible screen changes")) is None
    assert blueprint_demonstrations(_contract("none: no visible screen changes")) is None


def test_a_contract_holds_probe_and_ui_scenarios() -> None:
    text = _VALID + "\n" + _UI
    contract = _contract(text)
    assert blueprint_demonstrations(contract) == DemoSpec(
        "probe.py", (("first_case", "First result"),)
    )
    assert blueprint_tour(contract) == _UI_TOUR
    assert contract_rule_problems(_body(contract, "- new `probe.py`"), _FACTS) == []


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (_VALID + "\n- UI `first_case`: Duplicate", "first_case"),
        ("- UI `first`: One\n- UI `first`: Two", "first"),
        ("- UI bad: line", "- UI bad: line"),
        (
            "".join(f"- UI `id{i}`: Screen {i}\n" for i in range(7)),
            "1 to 6",
        ),
        ("- UI new wrong: Missing", "UI new wrong"),
        ("- UI `x`: ", "UI `x`"),
    ],
)
def test_blueprint_tour_rejects_malformed_ui_scenarios(text: str, message: str) -> None:
    contract = _contract(text)
    with pytest.raises(ValueError, match=message):
        blueprint_tour(contract)
    assert any(message in problem for problem in contract_rule_problems(_body(contract), _FACTS))

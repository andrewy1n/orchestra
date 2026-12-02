from __future__ import annotations

from pathlib import Path

import pytest
from conductor_support import PHASE, Cli, Phase, seed

from orchestra.canon.project import open_store
from orchestra.canon.project_config import ProjectConfig, load_project_config
from orchestra.conductor.landing import gate, landing
from orchestra.score.planning.phase import current_phase_model

CATALOG = """
[verify.stages]
task = ["unit"]
phase = ["unit"]
milestone = ["unit"]

[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[checks.test-canon]
kind = "dynamic"
command = "true"

[checks.test-tuner]
kind = "dynamic"
command = "true"

[checks.test-orchestra]
kind = "dynamic"
command = "true"
gate = "advise"

[checks.review]
kind = "review"
plugin = "review"
gate = "block"

[levels.phase]
trigger = "phase-verify"
budget = 60
checks = ["test-canon", "test-tuner", "test-orchestra", "review"]
"""


def _config(root: Path) -> ProjectConfig:
    (root / "orchestra.toml").write_text(CATALOG, encoding="utf-8")
    return load_project_config(root)


def _check_run(phase: Phase, check: str, result: str = "pass") -> None:
    phase.check_run(
        result,
        criterion=f"{PHASE}-{check}",
        subject=f"{PHASE}-{check}",
        runner=False,
        evidence_kind="static",
    )


def _terms(phase: Phase, config: ProjectConfig | None) -> dict[str, gate.Term]:
    project = open_store(phase.store)
    records = project.records()
    model = current_phase_model(PHASE, records)
    assert model is not None
    place = landing.phase_place(model, phase.store)
    terms = gate.gate_terms_for(records, model, place, config=config)
    return {term.name: term for term in terms}


@pytest.fixture
def phase(store: Path, cli: Cli) -> Phase:
    return seed(store, cli)


def test_gate_holds_only_when_all_pass(phase: Phase, tmp_path: Path) -> None:
    config = _config(tmp_path)
    _check_run(phase, "test-canon")
    _check_run(phase, "test-tuner")
    terms = _terms(phase, config)

    assert {"check-at-head:test-canon", "check-at-head:test-tuner", "check-at-head:review"} <= {
        name for name, term in terms.items() if term.holds
    }
    assert "check-at-head:test-orchestra" not in terms
    assert "suite-at-head" not in terms
    assert "review-at-head" not in terms
    assert gate.missing_terms(list(terms.values())) == []


def test_gate_does_not_hold_when_one_check_is_not_passing(phase: Phase, tmp_path: Path) -> None:
    config = _config(tmp_path)
    _check_run(phase, "test-canon")
    _check_run(phase, "test-tuner", "fail")
    terms = _terms(phase, config)

    assert "check-at-head:test-tuner" in terms
    assert not terms["check-at-head:test-tuner"].holds
    assert gate.missing_terms(list(terms.values()))


def test_gate_names_missing_and_failing_checks(phase: Phase, tmp_path: Path) -> None:
    config = _config(tmp_path)
    _check_run(phase, "test-canon", "fail")
    terms = _terms(phase, config)

    missing = gate.format_missing(gate.missing_terms(list(terms.values())))

    assert any(line.startswith("missing check-at-head:test-canon") for line in missing)
    assert any(line.startswith("missing check-at-head:test-tuner") for line in missing)
    assert not any("test-orchestra" in line for line in missing)


def test_gate_fails_closed_without_a_catalog(phase: Phase) -> None:
    terms = _terms(phase, None)

    assert gate.missing_terms(list(terms.values()))
    assert not any(name.startswith("check-at-head:") and t.holds for name, t in terms.items())

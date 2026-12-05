from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from conductor_support import HEAD, PHASE, Cli, Phase, seed
from conftest import git

from orchestra.canon.project import open_store
from orchestra.canon.project_config import ProjectConfig, load_project_config
from orchestra.conductor.landing import gate, landing
from orchestra.score.planning.phase import current_phase_model

CATALOG = """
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

NO_PHASE_VERIFY = """
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[checks.test-canon]
kind = "dynamic"
command = "true"

[levels.commit]
trigger = "commit"
budget = 60
checks = ["test-canon"]
"""


def _config(root: Path) -> ProjectConfig:
    (root / "orchestra.toml").write_text(CATALOG, encoding="utf-8")
    return load_project_config(root)


def _check_run(phase: Phase, check: str, result: str = "pass", *, revision: str = HEAD) -> None:
    phase.check_run(
        result,
        revision=revision,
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
    terms = gate.gate_terms_for(records, model, place, store=phase.store, config=config)
    return {term.name: term for term in terms}


@pytest.fixture
def phase(store: Path, cli: Cli) -> Phase:
    return seed(store, cli)


def _phase_head(phase: Phase) -> str:
    worktree = phase.repo / ".worktrees" / PHASE
    git(phase.repo, "worktree", "add", "-q", str(worktree), "phase/x")
    return git(worktree, "rev-parse", "HEAD").stdout.strip()


def test_gate_holds_only_when_all_pass(phase: Phase, tmp_path: Path) -> None:
    config = _config(tmp_path)
    head = _phase_head(phase)
    phase.review(revision=head)
    _check_run(phase, "test-canon", revision=head)
    _check_run(phase, "test-tuner", revision=head)
    terms = _terms(phase, config)

    assert {"check-at-head:test-canon", "check-at-head:test-tuner", "reviewer-pass-at-head"} <= {
        name for name, term in terms.items() if term.holds
    }
    assert "check-at-head:test-orchestra" not in terms
    assert "check-at-head:review" not in terms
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

    catalog = terms["check-at-head:catalog"]
    assert not catalog.holds
    assert catalog.detail == "no check catalog configured"


def test_gate_fails_closed_without_phase_verify_checks(phase: Phase, tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(NO_PHASE_VERIFY, encoding="utf-8")
    terms = _terms(phase, load_project_config(tmp_path))

    catalog = terms["check-at-head:catalog"]
    assert not catalog.holds
    assert catalog.detail == "no phase-verify checks configured"
    assert "check-at-head:test-canon" not in terms


def test_protected_paths_fail_closed_without_a_worktree(phase: Phase, tmp_path: Path) -> None:
    terms = _terms(phase, _config(tmp_path))

    term = terms["protected-paths-match-blueprint"]
    assert not term.holds
    assert term.detail == "no phase worktree to diff"


def test_review_kind_is_excluded_when_plugin_is_package_scoped(
    phase: Phase, tmp_path: Path
) -> None:
    config = _config(tmp_path)
    review = config.checks["review"]
    packaged = replace(review, id="pkg-review", plugin="pkg:review")
    phase_level = replace(
        config.levels["phase"], checks=(*config.levels["phase"].checks, "pkg-review")
    )
    configured = replace(
        config,
        checks={**config.checks, "pkg-review": packaged},
        levels={**config.levels, "phase": phase_level},
    )
    _check_run(phase, "test-canon")
    terms = _terms(phase, configured)

    assert "check-at-head:pkg-review" not in terms
    assert "check-at-head:review" not in terms
    assert "check-at-head:test-canon" in terms

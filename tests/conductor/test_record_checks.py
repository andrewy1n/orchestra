from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra.canon.derive import attach_derived_all
from orchestra.canon.project import Project
from orchestra.canon.project_config import ProjectConfig, load_project_config
from orchestra.canon.types import Record
from orchestra.conductor.verification.analyze_technique import AnalyzeTechnique
from orchestra.conductor.verification.levels import TriggerRun, run_trigger
from orchestra.conductor.verification.levels import runner as level_runner
from orchestra.score.planning.analyze import analyze_phase
from orchestra.tuner.plugins.api import PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult

PHASE = "target"
OTHER = "other"
EFFORT = "alpha"
STAGES = (("spec-approve", "spec"), ("design-approve", "design"), ("plan-approve", "plan"))
TRIGGERS = tuple(trigger for trigger, _ in STAGES)
ERRORS_BY_VARIANT: dict[str, dict[str, set[str]]] = {
    "clean": {"spec": set(), "design": set(), "plan": set()},
    "missing-acceptance": {"spec": set(), "design": set(), "plan": {"requirement-no-acceptance"}},
    "missing-design": {"spec": set(), "design": {"active-design-required"}, "plan": set()},
    "behavior-question": {
        "spec": {"blocking-behavior-question"},
        "design": {"blocking-behavior-question"},
        "plan": set(),
    },
}


def _config_text(trigger: str, kind: str = "static") -> str:
    return (
        "[verify.unit]\n"
        'runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]\n\n'
        "[checks.records]\n"
        f'kind = "{kind}"\n'
        'plugin = "analyze"\n\n'
        "[levels.records]\n"
        f'trigger = "{trigger}"\n'
        "budget = 60\n"
        'checks = ["records"]\n'
    )


def _write_config(root: Path, trigger: str, kind: str = "static") -> None:
    (root / "orchestra.toml").write_text(_config_text(trigger, kind), encoding="utf-8")


def _seed_phase(
    project: Project,
    slug: str,
    ordinal: int,
    items: dict[str, tuple[str, list[str]]],
    *,
    acceptance_items: Sequence[str],
    with_design: bool = True,
) -> None:
    requirements = [rid for rid, _ in items.values()]
    create(project, "score:phase", slug, {"title": slug, "ordinal": ordinal, "effort": EFFORT})
    lines = "\n".join(f"{rid}: Behave as stated." for rid in requirements)
    create(
        project,
        "score:specification",
        f"{slug}-spec",
        {"weight": "full", "phase": slug, "effort": EFFORT, "requirements": requirements},
        f"## Requirements\n\n{lines}\n\n## Acceptance criteria\n\nnone\n\n"
        "## Constraints\n\nnone\n\n## Non-goals\n\nnone\n\n## Invariants\n\nnone\n\n"
        "## Assumptions\n\nnone",
    )
    if with_design:
        create(
            project,
            "score:design",
            f"{slug}-design",
            {"phase": slug, "effort": EFFORT, "decisions": []},
        )
    for subject, (rid, depends_on) in items.items():
        create(
            project,
            "score:work-item",
            subject,
            {
                "title": subject,
                "phase": slug,
                "kind": "deliver",
                "assignee": "agent",
                "effort": EFFORT,
                "requirements": [rid],
                "touches": [f"src/{slug}.py"],
                "depends_on": list(depends_on),
            },
        )
        if subject in acceptance_items:
            create(
                project,
                "score:acceptance",
                subject,
                {
                    "criterion": subject,
                    "method": "check",
                    "phase": slug,
                    "effort": EFFORT,
                    "verify_command": "true",
                    "requirement": rid,
                },
            )


def _seed(root: Path, variant: str = "clean") -> list[Record]:
    project = make_project(root)
    create(project, "score:effort", EFFORT, {"goal": "Goal", "kind": "deliver"})
    _seed_phase(project, OTHER, 1, {"other-item": ("R1", [])}, acceptance_items=("other-item",))
    covered = ["target-first"]
    if variant != "missing-acceptance":
        covered.append("target-second")
    _seed_phase(
        project,
        PHASE,
        2,
        {"target-first": ("R1", []), "target-second": ("R2", ["other-item"])},
        acceptance_items=covered,
        with_design=variant != "missing-design",
    )
    if variant == "behavior-question":
        create(
            project,
            "score:continuity-question",
            "target-question",
            {
                "owner": "user",
                "blocking": True,
                "scope": "spec behavior",
                "phase": PHASE,
                "question": "Which behavior?",
            },
        )
    records = project.records()
    return attach_derived_all(records, project.derived(records))


def _spy(monkeypatch: pytest.MonkeyPatch) -> list[tuple[PluginContext, TechniqueResult]]:
    calls: list[tuple[PluginContext, TechniqueResult]] = []
    original = AnalyzeTechnique.run

    def recording(
        self: AnalyzeTechnique, config: ProjectConfig, context: PluginContext
    ) -> TechniqueResult:
        result = original(self, config, context)
        calls.append((context, result))
        return result

    monkeypatch.setattr(AnalyzeTechnique, "run", recording)
    return calls


def _run(
    root: Path, trigger: str, phase: str | None, records: Sequence[Record] | None
) -> TriggerRun:
    return run_trigger(root, trigger, "rev1", base=None, phase=phase, records=records)


def _keys(records: Sequence[Record]) -> set[tuple[str, str]]:
    return {(record["record_type"], record["subject"]) for record in records}


@pytest.mark.parametrize("variant", tuple(ERRORS_BY_VARIANT))
@pytest.mark.parametrize(("trigger", "stage"), STAGES)
def test_record_check_result_equals_full_store_analysis(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    trigger: str,
    stage: str,
    variant: str,
) -> None:
    records = _seed(tmp_path, variant)
    _write_config(tmp_path, trigger)
    calls = _spy(monkeypatch)
    expected = analyze_phase(records, PHASE, stage, load_project_config(tmp_path).executor_settings)
    errors = {f.code for f in expected.findings if f.severity == "error"}
    assert errors == ERRORS_BY_VARIANT[variant][stage]
    assert "touches-overlap" not in {f.code for f in expected.findings}

    run = _run(tmp_path, trigger, PHASE, records)

    assert len(calls) == 1
    context, result = calls[0]
    assert (context.phase, context.analysis_stage, context.revision) == (PHASE, stage, "rev1")
    assert result.output == {"findings": [f.to_dict() for f in expected.findings]}
    verdict = "pass" if expected.ok else "fail"
    assert result.verdict == verdict
    assert [outcome.status for outcome in run.outcomes] == [verdict]
    assert run.blocked is not expected.ok


@pytest.mark.parametrize(("trigger", "stage"), STAGES)
def test_record_check_receives_only_the_records_of_the_phase_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, trigger: str, stage: str
) -> None:
    records = _seed(tmp_path)
    _write_config(tmp_path, trigger)
    calls = _spy(monkeypatch)

    _run(tmp_path, trigger, PHASE, records)

    assert len(calls) == 1
    passed = _keys(calls[0][0].phase_records)
    assert {("score:phase", PHASE), ("score:specification", f"{PHASE}-spec")} <= passed
    assert (("score:design", f"{PHASE}-design") in passed) is (stage != "spec")
    unrelated = {
        ("score:effort", EFFORT),
        ("score:phase", OTHER),
        ("score:specification", f"{OTHER}-spec"),
        ("score:design", f"{OTHER}-design"),
        ("score:acceptance", "other-item"),
    }
    assert passed.isdisjoint(unrelated)


def _only_failure(run: TriggerRun) -> str:
    assert [outcome.status for outcome in run.outcomes] == ["fail"]
    assert run.blocked
    return run.outcomes[0].reason


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_record_check_without_a_phase_fails(tmp_path: Path, trigger: str) -> None:
    records = _seed(tmp_path)
    _write_config(tmp_path, trigger)

    assert "phase" in _only_failure(_run(tmp_path, trigger, None, records))


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_record_check_for_an_unknown_phase_fails(tmp_path: Path, trigger: str) -> None:
    records = _seed(tmp_path)
    _write_config(tmp_path, trigger)

    assert "nope" in _only_failure(_run(tmp_path, trigger, "nope", records))


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_record_check_without_records_fails(tmp_path: Path, trigger: str) -> None:
    _write_config(tmp_path, trigger)

    assert "records" in _only_failure(_run(tmp_path, trigger, PHASE, None))


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_record_check_with_empty_records_fails_with_a_reason(tmp_path: Path, trigger: str) -> None:
    _write_config(tmp_path, trigger)

    assert _only_failure(_run(tmp_path, trigger, PHASE, ()))


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_record_check_with_a_missing_plugin_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, trigger: str
) -> None:
    records = _seed(tmp_path)
    _write_config(tmp_path, trigger)
    config = load_project_config(tmp_path)
    broken = replace(config, checks={"records": replace(config.checks["records"], plugin="absent")})

    def load_broken(root: Path) -> ProjectConfig:
        del root
        return broken

    monkeypatch.setattr(level_runner, "load_project_config", load_broken)

    assert "absent" in _only_failure(_run(tmp_path, trigger, PHASE, records))


@pytest.mark.parametrize("trigger", TRIGGERS)
def test_record_check_that_raises_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, trigger: str
) -> None:
    records = _seed(tmp_path)
    _write_config(tmp_path, trigger)

    def explode(
        self: AnalyzeTechnique, config: ProjectConfig, context: PluginContext
    ) -> TechniqueResult:
        del self, config, context
        raise RuntimeError("analysis exploded")

    monkeypatch.setattr(AnalyzeTechnique, "run", explode)

    assert "analysis exploded" in _only_failure(_run(tmp_path, trigger, PHASE, records))


def test_other_triggers_leave_a_plugin_check_awaiting_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _seed(tmp_path)
    _write_config(tmp_path, "phase-verify", kind="human")
    calls = _spy(monkeypatch)

    run = run_trigger(
        tmp_path,
        "phase-verify",
        "rev1",
        base="main",
        changed_paths=(),
        phase=PHASE,
        records=records,
    )

    assert [outcome.status for outcome in run.outcomes] == ["awaiting-input"]
    assert calls == []


def test_record_check_that_exceeds_its_timeout_reports_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records = _seed(tmp_path)
    text = _config_text("plan-approve").replace(
        'plugin = "analyze"\n', 'plugin = "analyze"\ntimeout = 1\n'
    )
    (tmp_path / "orchestra.toml").write_text(text, encoding="utf-8")
    release = threading.Event()
    original = AnalyzeTechnique.run

    def stuck(
        self: AnalyzeTechnique, config: ProjectConfig, context: PluginContext
    ) -> TechniqueResult:
        release.wait(10)
        return original(self, config, context)

    monkeypatch.setattr(AnalyzeTechnique, "run", stuck)

    try:
        run = _run(tmp_path, "plan-approve", PHASE, records)
    finally:
        release.set()

    [outcome] = run.outcomes
    assert (outcome.status, outcome.timed_out) == ("timeout", True)
    assert outcome.duration_s < 5
    assert run.blocked

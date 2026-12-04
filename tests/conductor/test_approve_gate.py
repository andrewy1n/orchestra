from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest
from canon_support import create, make_project
from interfaces.interfaces_support import Result, invoke

from orchestra.canon.errors import StaleWriteError
from orchestra.canon.project import Project
from orchestra.canon.project_config import ProjectConfig
from orchestra.canon.types import Record
from orchestra.conductor.briefs.command_writes import COMMAND_WRITES
from orchestra.conductor.phases.workflow.workflow_review import record_step_review
from orchestra.conductor.verification.analyze_technique import AnalyzeTechnique
from orchestra.conductor.verification.levels import runner as level_runner
from orchestra.score.workflow.workflow_reviews import Step, WorkflowReviewError
from orchestra.tools import Git
from orchestra.tuner.catalog import FIRED_TRIGGERS
from orchestra.tuner.plugins.api import PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult

PHASE = "target"
EFFORT = "alpha"
RAN = "ran.log"
BASE_CONFIG = (
    '[verify.unit]\nrunner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]\n\n'
)


@dataclass(frozen=True)
class Stage:
    step: Step
    trigger: str
    upstream: tuple[Step, ...]


STAGES = (
    Stage("spec", "spec-approve", ()),
    Stage("design", "design-approve", ("spec",)),
    Stage("tasks", "plan-approve", ("spec", "design")),
)
STAGE_IDS = ("spec", "design", "plan")
every_stage = pytest.mark.parametrize("stage", STAGES, ids=STAGE_IDS)


@dataclass(frozen=True)
class Check:
    name: str
    exit_code: int = 0
    kind: str = "static"
    gate: str | None = None
    command: str | None = None
    plugin: str | None = None
    timeout: int | None = None


def _check_text(check: Check) -> str:
    lines = [f"[checks.{check.name}]", f'kind = "{check.kind}"']
    if check.plugin is not None:
        lines.append(f'plugin = "{check.plugin}"')
    elif check.kind != "human":
        command = check.command or f"echo {check.name} >> {RAN}; exit {check.exit_code}"
        lines.append(f"command = '{command}'")
    if check.gate is not None:
        lines.append(f'gate = "{check.gate}"')
    if check.timeout is not None:
        lines.append(f"timeout = {check.timeout}")
    return "\n".join(lines) + "\n\n"


def _config_text(levels: Mapping[str, tuple[str, Sequence[Check]]]) -> str:
    checks = {check.name: check for _, listed in levels.values() for check in listed}
    text = BASE_CONFIG + "".join(_check_text(check) for check in checks.values())
    for name, (trigger, listed) in levels.items():
        names = ", ".join(f'"{check.name}"' for check in listed)
        text += f'[levels.{name}]\ntrigger = "{trigger}"\nbudget = 60\nchecks = [{names}]\n\n'
    return text


def _write_uncommitted(root: Path, text: str) -> None:
    (root / "orchestra.toml").write_text(text, encoding="utf-8")


def _write(root: Path, text: str) -> None:
    _write_uncommitted(root, text)
    git = Git(root)
    git.text("add", "orchestra.toml")
    git.text("commit", "-q", "--allow-empty", "-m", "Configure checks")


def _configure(root: Path, trigger: str, *checks: Check) -> None:
    _write(root, _config_text({"gate": (trigger, checks)}))


def _seed(root: Path, *, with_acceptance: bool = True) -> Project:
    project = make_project(root)
    create(project, "score:effort", EFFORT, {"goal": "Goal", "kind": "deliver"})
    create(project, "score:phase", PHASE, {"title": PHASE, "ordinal": 1, "effort": EFFORT})
    create(
        project,
        "score:specification",
        f"{PHASE}-spec",
        {"weight": "full", "phase": PHASE, "effort": EFFORT, "requirements": ["R1"]},
        "## Requirements\n\nR1: Behave as stated.\n\n## Acceptance criteria\n\nnone\n\n"
        "## Constraints\n\nnone\n\n## Non-goals\n\nnone\n\n## Invariants\n\nnone\n\n"
        "## Assumptions\n\nnone",
    )
    create(
        project,
        "score:design",
        f"{PHASE}-design",
        {"phase": PHASE, "effort": EFFORT, "decisions": []},
    )
    create(
        project,
        "score:work-item",
        "item",
        {
            "title": "item",
            "phase": PHASE,
            "kind": "deliver",
            "assignee": "agent",
            "effort": EFFORT,
            "requirements": ["R1"],
            "touches": ["src/target.py"],
        },
    )
    if with_acceptance:
        create(
            project,
            "score:acceptance",
            "item",
            {
                "criterion": "item",
                "method": "check",
                "phase": PHASE,
                "effort": EFFORT,
                "verify_command": "true",
                "requirement": "R1",
            },
        )
    return project


def _artifact(project: Project, step: Step) -> Record:
    if step == "spec":
        return project.resolve("score:specification", f"{PHASE}-spec")
    if step == "design":
        return project.resolve("score:design", f"{PHASE}-design")
    return project.resolve("score:phase", PHASE)


def _review(project: Project, step: Step) -> Record:
    return record_step_review(
        project,
        phase=PHASE,
        step=step,
        artifact=_artifact(project, step),
        authority="user-approval",
        basis="Approved.",
    )


def _ready(root: Path, stage: Stage, *, with_acceptance: bool = True) -> Project:
    project = _seed(root, with_acceptance=with_acceptance)
    for step in stage.upstream:
        _review(project, step)
    return project


def _of_type(project: Project, record_type: str) -> list[Record]:
    return [record for record in project.records() if record["record_type"] == record_type]


def _check_runs(project: Project) -> dict[str, Record]:
    runs = _of_type(project, "tuner:check-run")
    found = {str(record["payload"]["check"]): record for record in runs}
    assert len(found) == len(runs)
    return found


def _results(project: Project) -> dict[str, str]:
    return {name: str(run["payload"]["result"]) for name, run in _check_runs(project).items()}


def _reviewed(project: Project, step: Step) -> bool:
    return any(r["payload"]["step"] == step for r in _of_type(project, "score:step-review"))


def _ran(root: Path) -> list[str]:
    log = root / RAN
    return log.read_text(encoding="utf-8").split() if log.exists() else []


def _refusal(project: Project, step: Step) -> str:
    with pytest.raises(WorkflowReviewError) as raised:
        _review(project, step)
    assert not _reviewed(project, step)
    return str(raised.value)


def _cli_review(root: Path, project: Project, step: Step, *extra: str) -> Result:
    argv = [
        "workflow",
        "review",
        PHASE,
        step,
        "--artifact",
        _artifact(project, step)["id"],
        "--authority",
        "user-approval",
        "--basis",
        "Approved.",
        *extra,
    ]
    return invoke("orchestra", argv, root)


@every_stage
def test_approve_review_runs_every_check_of_every_bound_level(tmp_path: Path, stage: Stage) -> None:
    project = _ready(tmp_path, stage)
    others = {
        other.step: (other.trigger, (Check(f"other-{other.step}", exit_code=1),))
        for other in STAGES
        if other is not stage
    }
    _write(
        tmp_path,
        _config_text(
            {
                "first": (stage.trigger, (Check("one"), Check("two"))),
                "second": (stage.trigger, (Check("three"),)),
                **others,
            }
        ),
    )

    review = _review(project, stage.step)

    assert review["payload"]["step"] == stage.step
    assert sorted(_ran(tmp_path)) == ["one", "three", "two"]
    runs = _check_runs(project)
    assert set(runs) == {"one", "two", "three"}
    head = Git(tmp_path).head()
    for name, run in runs.items():
        assert run["subject"] == PHASE
        payload = run["payload"]
        assert payload["criterion_id"] == f"{PHASE}-{name}"
        assert payload["trigger"] == stage.trigger
        assert payload["levels"] == (["second"] if name == "three" else ["first"])
        assert payload["revision"] == head
        assert payload["result"] == "pass"
        assert payload["effort"] == EFFORT
        assert payload["exit_code"] == 0


@every_stage
def test_approve_review_runs_record_check_on_derived_store_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: Stage
) -> None:
    project = _ready(tmp_path, stage)
    _configure(tmp_path, stage.trigger, Check("records", plugin="analyze"))
    contexts: list[PluginContext] = []
    original = AnalyzeTechnique.run

    def recording(
        self: AnalyzeTechnique, config: ProjectConfig, context: PluginContext
    ) -> TechniqueResult:
        contexts.append(context)
        return original(self, config, context)

    monkeypatch.setattr(AnalyzeTechnique, "run", recording)

    _review(project, stage.step)

    assert [context.phase for context in contexts] == [PHASE]
    assert contexts[0].phase_records
    assert all("derived" in record for record in contexts[0].phase_records)
    assert _results(project) == {"records": "pass"}
    assert _reviewed(project, stage.step)


@every_stage
def test_approve_review_existing_review_runs_nothing(tmp_path: Path, stage: Stage) -> None:
    project = _ready(tmp_path, stage)
    _configure(tmp_path, stage.trigger, Check("one"))
    first = _review(project, stage.step)
    _write(tmp_path, "not = [toml")

    again = _review(project, stage.step)

    assert again["id"] == first["id"]
    assert _ran(tmp_path) == ["one"]
    assert _results(project) == {"one": "pass"}


@pytest.mark.parametrize("step", ("execute", "verify"))
def test_plan_later_step_review_runs_no_approve_checks(tmp_path: Path, step: Step) -> None:
    project = _seed(tmp_path)
    _write(
        tmp_path,
        _config_text({s.step: (s.trigger, (Check(s.step, exit_code=1),)) for s in STAGES}),
    )

    _review(project, step)

    assert _ran(tmp_path) == []
    assert _check_runs(project) == {}


@every_stage
def test_refuse_blocking_failure_writes_check_runs_and_no_review(
    tmp_path: Path, stage: Stage
) -> None:
    project = _ready(tmp_path, stage)
    _configure(
        tmp_path,
        stage.trigger,
        Check("lint-broken", exit_code=3),
        Check("healthy"),
        Check("types-broken", exit_code=1),
    )

    message = _refusal(project, stage.step)

    assert "lint-broken" in message
    assert "types-broken" in message
    assert "healthy" not in message
    assert _results(project) == {"lint-broken": "fail", "healthy": "pass", "types-broken": "fail"}
    assert _check_runs(project)["lint-broken"]["payload"]["exit_code"] == 3
    assert sorted(_ran(tmp_path)) == ["healthy", "lint-broken", "types-broken"]


def test_refuse_plan_review_when_record_analysis_fails(tmp_path: Path) -> None:
    project = _ready(tmp_path, STAGES[2], with_acceptance=False)
    _configure(tmp_path, "plan-approve", Check("records", plugin="analyze"))

    assert "records" in _refusal(project, "tasks")
    assert _results(project) == {"records": "fail"}


@every_stage
def test_refuse_blocking_check_timeout(tmp_path: Path, stage: Stage) -> None:
    project = _ready(tmp_path, stage)
    _configure(tmp_path, stage.trigger, Check("slow", command="sleep 5", timeout=1))

    assert "slow" in _refusal(project, stage.step)
    payload = _check_runs(project)["slow"]["payload"]
    assert payload["result"] == "fail"
    assert payload["timed_out"] is True


@every_stage
def test_refuse_blocking_check_awaiting_input(tmp_path: Path, stage: Stage) -> None:
    project = _ready(tmp_path, stage)
    _configure(tmp_path, stage.trigger, Check("sign-off", kind="human"))

    assert "sign-off" in _refusal(project, stage.step)
    assert "pass" not in _results(project).values()


def test_refuse_then_record_after_the_check_passes(tmp_path: Path) -> None:
    project = _seed(tmp_path)
    _configure(tmp_path, "spec-approve", Check("one", exit_code=1))
    _refusal(project, "spec")
    _configure(tmp_path, "spec-approve", Check("one"))

    _review(project, "spec")

    assert _reviewed(project, "spec")
    runs = _of_type(project, "tuner:check-run")
    assert sorted(str(run["payload"]["result"]) for run in runs) == ["fail", "pass"]


@every_stage
def test_approve_review_advisory_failure_records_review_and_warns(
    tmp_path: Path, stage: Stage
) -> None:
    project = _ready(tmp_path, stage)
    _configure(
        tmp_path, stage.trigger, Check("advice", exit_code=1, gate="advise"), Check("healthy")
    )

    result = _cli_review(tmp_path, project, stage.step, "--json")

    assert result.code == 0, result.err
    assert json.loads(result.out)["review"]["payload"]["step"] == stage.step
    assert "advice" in result.err
    assert "healthy" not in result.err
    assert _results(project) == {"advice": "fail", "healthy": "pass"}
    assert _reviewed(project, stage.step)


@every_stage
def test_refuse_cli_review_names_the_check_and_declares_its_writes(
    tmp_path: Path, stage: Stage
) -> None:
    project = _ready(tmp_path, stage)
    _configure(tmp_path, stage.trigger, Check("lint-broken", exit_code=1))
    before = {record["id"] for record in project.records()}

    result = _cli_review(tmp_path, project, stage.step)

    assert result.code != 0
    assert "lint-broken" in result.err
    written = {r["record_type"] for r in project.records() if r["id"] not in before}
    assert written == {"tuner:check-run"}
    assert written <= set(COMMAND_WRITES["workflow review"])


def _invalid_toml(root: Path) -> None:
    _write(root, "not = [toml")


def _unreadable(root: Path) -> None:
    (root / "orchestra.toml").unlink()
    (root / "orchestra.toml").mkdir()


def _deleted_with_committed_levels(root: Path) -> None:
    _configure(root, "spec-approve", Check("one"))
    (root / "orchestra.toml").unlink()


def _no_git(root: Path) -> None:
    _configure(root, "spec-approve", Check("one"))
    shutil.rmtree(root / ".git")


@pytest.mark.parametrize(
    "damage",
    (_invalid_toml, _unreadable, _deleted_with_committed_levels, _no_git),
    ids=("invalid-toml", "unreadable", "deleted-with-committed-levels", "no-git"),
)
def test_refuse_spec_review_when_checks_cannot_run(
    tmp_path: Path, damage: Callable[[Path], None]
) -> None:
    project = _seed(tmp_path)
    damage(tmp_path)

    _refusal(project, "spec")


@every_stage
def test_refuse_when_the_runner_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: Stage
) -> None:
    project = _ready(tmp_path, stage)
    _configure(tmp_path, stage.trigger, Check("one"))

    def explode(*args: object, **kwargs: object) -> level_runner.CheckOutcome:
        del args, kwargs
        raise RuntimeError("runner exploded")

    monkeypatch.setattr(level_runner, "run_check", explode)

    assert "runner exploded" in _refusal(project, stage.step)


@every_stage
def test_approve_review_detects_a_store_change_during_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: Stage
) -> None:
    project = _ready(tmp_path, stage)
    _configure(tmp_path, stage.trigger, Check("one"))
    original = level_runner._shell

    def concurrent(
        command: str, *, cwd: Path, env: Mapping[str, str], timeout: int
    ) -> level_runner._Completed:
        create(project, "score:effort", "intruder", {"goal": "Other", "kind": "deliver"})
        return original(command, cwd=cwd, env=env, timeout=timeout)

    monkeypatch.setattr(level_runner, "_shell", concurrent)

    with pytest.raises(StaleWriteError):
        _review(project, stage.step)
    assert not _reviewed(project, stage.step)


@pytest.mark.parametrize("config", ("no-approve-level", "deleted", "never-committed"))
def test_spec_review_without_approve_levels_is_unchanged(tmp_path: Path, config: str) -> None:
    project = _seed(tmp_path)
    if config == "no-approve-level":
        _configure(tmp_path, "commit", Check("one", exit_code=1))
        shutil.rmtree(tmp_path / ".git")
    elif config == "deleted":
        (tmp_path / "orchestra.toml").unlink()
    else:
        git = Git(tmp_path)
        git.text("rm", "-q", "orchestra.toml")
        git.text("commit", "-qm", "Remove config")

    _review(project, "spec")

    assert _reviewed(project, "spec")
    assert _check_runs(project) == {}
    assert _ran(tmp_path) == []


@every_stage
def test_approve_trigger_is_fired(stage: Stage) -> None:
    assert stage.trigger in FIRED_TRIGGERS


def test_spec_review_analysis_errors_run_no_checks(tmp_path: Path) -> None:
    project = _seed(tmp_path)
    create(
        project,
        "score:continuity-question",
        "blocker",
        {
            "owner": "user",
            "blocking": True,
            "scope": "specification",
            "phase": PHASE,
            "question": "Which behavior?",
        },
    )
    _configure(tmp_path, "spec-approve", Check("one"))

    _refusal(project, "spec")

    assert _ran(tmp_path) == []
    assert _check_runs(project) == {}


@every_stage
def test_approve_review_reports_a_level_that_runs_longer_than_its_budget(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], stage: Stage
) -> None:
    project = _ready(tmp_path, stage)
    text = _config_text({"gate": (stage.trigger, (Check("slow", command="sleep 1.2"),))})
    _write(tmp_path, text.replace("budget = 60", "budget = 1"))
    capsys.readouterr()

    _review(project, stage.step)

    assert "warning: level gate ran longer than its 1s budget" in capsys.readouterr().err
    assert _results(project) == {"slow": "pass"}
    assert _reviewed(project, stage.step)


def _uncommitted_edit(root: Path) -> None:
    _configure(root, "spec-approve", Check("one"))
    _write_uncommitted(root, _config_text({"gate": ("spec-approve", (Check("two"),))}))


def _uncommitted_removal(root: Path) -> None:
    _configure(root, "spec-approve", Check("one"))
    _write_uncommitted(root, BASE_CONFIG)


def _never_committed(root: Path) -> None:
    git = Git(root)
    git.text("rm", "-q", "orchestra.toml")
    git.text("commit", "-qm", "Remove config")
    _write_uncommitted(root, _config_text({"gate": ("spec-approve", (Check("one"),))}))


@pytest.mark.parametrize(
    "change",
    (_uncommitted_edit, _uncommitted_removal, _never_committed),
    ids=("edited", "approve-level-removed", "never-committed"),
)
def test_refuse_spec_review_when_the_config_differs_from_head(
    tmp_path: Path, change: Callable[[Path], None]
) -> None:
    project = _seed(tmp_path)
    change(tmp_path)

    assert "orchestra.toml differs from HEAD" in _refusal(project, "spec")
    assert _check_runs(project) == {}
    assert _ran(tmp_path) == []


def test_spec_review_ignores_an_uncommitted_config_without_approve_levels(tmp_path: Path) -> None:
    project = _seed(tmp_path)
    _write_uncommitted(tmp_path, _config_text({"gate": ("commit", (Check("one", exit_code=1),))}))

    _review(project, "spec")

    assert _reviewed(project, "spec")
    assert _check_runs(project) == {}

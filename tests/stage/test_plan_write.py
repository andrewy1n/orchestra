from __future__ import annotations

import io
import json
import multiprocessing
from collections.abc import Iterable, Iterator, Sequence
from multiprocessing.connection import Connection
from pathlib import Path

import pytest
from canon_support import create
from deliver_run_support import Call, FakeRunner, failed
from deliver_support import EFFORT, PHASE, add_blueprint, add_item, git, make_world

from orchestra import cli
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.workspace import data_dir
from orchestra.conductor.landing.landing import LandingPlaceError
from orchestra.conductor.phases.progress.blueprint_check import blueprint_problems
from orchestra.score.lookups import live_work_items
from orchestra.score.planning.blueprint import current_blueprint_record
from orchestra.score.planning.templates import blueprint_brief, phase_outline_brief
from orchestra.stage import plan_write
from orchestra.stage.deliver import preflight
from orchestra.stage.deliver.routing import NO_FLAGS, RunnerFlags
from orchestra.tools.cli_tool import ProcessLock
from orchestra.tuner.selection.coverage_map import MAP_FILENAME, SCHEMA_VERSION
from tests.conductor.test_blueprint_check import V2_BODY

V3_BODY = V2_BODY.replace("### Non-goals", "### Demonstrations\n\nnone\n\n### Non-goals")
V4_BODY = V3_BODY.replace("### Non-goals", "### States and failures\n\nnone\n\n### Non-goals")

PASS = '{"verdict":"PASS","gaps":[]}'
GAPS = (
    '{"verdict":"NEEDS_WORK","gaps":['
    '{"cause":"A","gap":"Gap","evidence":"base.txt:1","fix":"Clarify the plan"}]}'
)
AGENTS = """
[agents]
tier_order = ["review", "writers"]
quota_wait_max_s = 0
[agents.runners.one]
adapter = "claude-cli"
model = "one"
[agents.runners.two]
adapter = "claude-cli"
model = "two"
[agents.tiers.review]
pool = ["one", "two"]
policy = "preference"
[agents.tiers.writers]
pool = ["two", "one"]
policy = "preference"
[agents.sizes]
XS = "review"
S = "review"
M = "review"
L = "review"
XL = "review"
[agents.roles]
review = "review"
repair = "review"
plan = "writers"
"""


def reply(*, body: str = V4_BODY, outline: str = "", gaps: str = "", size: str = "M") -> str:
    sections = [f"<<< OUTLINE >>>\n{outline.rstrip(chr(10))}\n"] if outline else []
    sections.extend(
        [
            '<<< BLUEPRINT >>>\n{"domain":"general"}\n' + body.rstrip() + "\n",
            "<<< WORK ITEM >>>\n"
            + json.dumps(
                {
                    "slug": "task",
                    "title": "Task",
                    "size": size,
                    "requirements": ["R1"],
                    "touches": ["module.py", "tests/old/test_new.py"],
                    "depends_on": [],
                }
            )
            + "\n## Description\n\nImplement R1.\n\n## Approach\n\nUpdate the module and test it.\n",
        ]
    )
    if gaps:
        sections.append(f"<<< GAPS >>>\n{gaps}\n")
    return "".join(sections) + "<<< END >>>"


def world(tmp_path: Path, *, config: str = "") -> tuple[Project, Path]:
    project, repo = make_world(
        tmp_path,
        items={},
        blueprint=False,
        config=config
        + (
            '\n[verify.test-impacted]\nbase = "main"\nmax_map_age_days = 14\n'
            'batches = [["tests/old"]]\n[ci.workflows]\nschedule = ".github/workflows/scheduled.yml"\n'
        ),
    )
    (repo / "module.py").write_text("pass\n")
    tests = repo / "tests" / "old"
    tests.mkdir(parents=True)
    (tests / "test_module.py").write_text("pass\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "Add module and test")
    return project, repo


def directory(repo: Path) -> Path:
    return repo / ".git" / "orchestra" / "plan-write" / PHASE


def phase_record(project: Project) -> Record:
    record = project.find("score:phase", PHASE)
    assert record is not None
    return record


def run(
    project: Project,
    repo: Path,
    runner: FakeRunner,
    *,
    flags: RunnerFlags = NO_FLAGS,
) -> plan_write.PlanResult:
    return plan_write.run(
        project,
        repo,
        PHASE,
        stream=io.StringIO(),
        adapter_for=lambda spec: runner,
        flags=flags,
    )


def scripted(answers: Sequence[str]) -> FakeRunner:
    remaining = iter(answers)
    return FakeRunner(lambda call: next(remaining))


def test_command_writes_one_checked_plan_and_can_run_again(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project, repo = world(tmp_path, config=AGENTS)
    outline = phase_record(project).get("body", "").replace("\n\np\n", "\n\nUpdated problem.\n")
    runner = scripted([reply(outline=outline), PASS])
    monkeypatch.setattr(plan_write, "configured_adapter", lambda spec: runner)
    monkeypatch.chdir(repo)
    assert cli.main(["plan", "write", PHASE]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["result"] == "planned"
    assert result["phase_id"] == phase_record(project)["id"]
    assert phase_record(project).get("body", "") == outline
    records = project.records()
    blueprint = current_blueprint_record(records, PHASE)
    assert blueprint is not None
    assert blueprint["id"] == result["blueprint"]
    assert blueprint["payload"]["template_version"] == 4
    assert blueprint["payload"]["contract_sha256"] == result["contract_sha256"]
    items = live_work_items(PHASE, records)
    assert [item["id"] for item in items] == result["work_items"]
    assert [item["payload"]["assignee"] for item in items] == ["agent"]
    assert blueprint_problems(records, PHASE, repo, project=project) == ()
    assert result["revision"] == git(repo, "rev-parse", "main")
    assert result["runners"] == [
        {"role": "plan", "runner": "two"},
        {"role": "review", "runner": "one"},
    ]
    assert json.loads(Path(result["report"]).read_text()) == result
    (data_dir(project) / MAP_FILENAME).write_text(
        json.dumps(
            {
                "schema_version": SCHEMA_VERSION,
                "commit": result["revision"],
                "entries": {"module.py": ["tests/old/test_module.py"]},
            }
        )
    )
    assert preflight.prepare(project, repo, PHASE).blueprint.record["id"] == blueprint["id"]
    assert cli.main(["plan", "write", PHASE]) == 0
    assert json.loads(capsys.readouterr().out)["result"] == "already-planned"
    assert project.records() == records
    assert [call.role for call in runner.calls] == ["plan", "review"]
    assert not (directory(repo) / "tree").exists()


def test_reads_landing_base_and_shared_templates(tmp_path: Path) -> None:
    project, repo = world(tmp_path)
    git(repo, "checkout", "-qb", "planning-base")
    git(repo, "mv", "module.py", "only-at-base.py")
    git(repo, "commit", "-qm", "Rename the module")
    git(repo, "checkout", "-q", "main")
    old = phase_record(project)
    project.supersede(
        old["id"], body=old.get("body", "").replace("base: main", "base: planning-base")
    )

    def answer(call: Call) -> str:
        assert (call.cwd / "only-at-base.py").exists()
        assert not (call.cwd / "module.py").exists()
        if call.role == "review":
            return PASS
        assert git(call.cwd, "branch", "--show-current") == ""
        assert call.prompt.index(blueprint_brief()) < call.prompt.index(phase_outline_brief())
        assert call.prompt.index(phase_outline_brief()) < call.prompt.index("# Job instructions")
        assert "Never run canon or orchestra" in call.prompt
        return reply(body=V4_BODY.replace("edit `module.py", "edit `only-at-base.py")).replace(
            '"module.py"', '"only-at-base.py"'
        )

    assert run(project, repo, FakeRunner(answer)).result == "planned"
    assert git(repo, "branch", "--show-current") == "main"
    assert not (repo / "only-at-base.py").exists()
    assert not (directory(repo) / "tree").exists()


@pytest.mark.parametrize(
    ("scenario", "message"),
    [
        ("missing", "is not planned"),
        ("status", "is not planned"),
        ("landing", "no ## Landing"),
        ("outline", "malformed Requires"),
        ("dependency", "required phase 'earlier' is not done"),
        ("blueprint", "missing live work items"),
        ("item", "missing an active blueprint"),
        ("broken", "missing section"),
        ("base", "cannot update local branch milestone/missing"),
    ],
)
def test_refusals_start_no_job(tmp_path: Path, scenario: str, message: str) -> None:
    project, repo = make_world(tmp_path, items={}, blueprint=False, landing=scenario != "landing")
    old = phase_record(project)
    if scenario == "missing":
        project.update(old["id"], transition="withdrawn")
    if scenario == "status":
        project.update(old["id"], transition="in_progress")
    if scenario == "outline":
        project.supersede(old["id"], body=old.get("body", "") + "\n## Requires\n\n- broken\n")
    if scenario == "dependency":
        create(
            project,
            "score:phase",
            "earlier",
            {"title": "Earlier", "ordinal": 0, "effort": EFFORT},
            "## Problem\n\nP\n\n## Approach\n\nA\n\n## Provides\n\n- API\n\n## Exit criteria\n\nDone.",
        )
        project.supersede(
            old["id"], body=old.get("body", "") + "\n## Requires\n\n- `earlier`: API\n"
        )
    if scenario in {"blueprint", "broken"}:
        add_blueprint(
            project, "## Contract\n\nR1: It works.\n\n## Implementation Plan\n\nIncomplete."
        )
    if scenario in {"item", "broken"}:
        add_item(project, "other")
    if scenario == "base":
        project.supersede(
            old["id"], body=old.get("body", "").replace("base: main", "base: milestone/missing")
        )
    snapshot = project.records()
    runner = scripted([])
    error = LandingPlaceError if scenario == "landing" else plan_write.PlanRefused
    with pytest.raises(error, match=message):
        run(project, repo, runner)
    assert not runner.calls
    assert project.records() == snapshot
    assert not (directory(repo) / "tree").exists()


@pytest.mark.parametrize(
    ("answers", "roles", "result", "reason"),
    [
        (["cut", reply(), PASS], ["plan", "plan", "review"], "planned", None),
        ([reply(size="wrong"), reply(), PASS], ["plan", "plan", "review"], "planned", None),
        (["cut"] * 3, ["plan"] * 3, "stopped", "invalid-answer"),
        (
            [reply(body=V4_BODY.replace("### Risks", "### Missing"))] * 3,
            ["plan"] * 3,
            "stopped",
            "check-failed",
        ),
        (
            [reply(), GAPS, reply(gaps='[{"number":1,"status":"rejected","reason":"Covered."}]')],
            ["plan", "review", "plan"],
            "planned",
            None,
        ),
        (
            [reply(), GAPS, "cut", "cut", "cut"],
            ["plan", "review", "plan", "plan", "plan"],
            "stopped",
            "invalid-answer",
        ),
        ([reply(), "review gave no verdict"], ["plan", "review"], "planned", None),
    ],
)
def test_round_limits_and_feedback(
    tmp_path: Path,
    answers: list[str],
    roles: list[str],
    result: str,
    reason: str | None,
) -> None:
    project, repo = world(tmp_path)
    before = project.records()
    runner = scripted(answers)
    outcome = run(project, repo, runner)
    assert outcome.result == result
    assert outcome.fields.get("reason") == reason
    assert [call.role for call in runner.calls] == roles
    if answers[0] == "cut":
        assert "missing <<< END >>> marker" in runner.calls[1].prompt
        assert "omit the <<< GAPS >>> block" in runner.calls[1].prompt
    if answers[1:3] == [GAPS, "cut"]:
        assert "omit the <<< GAPS >>> block" not in runner.calls[3].prompt
    if reason == "check-failed":
        assert "blueprint: missing section ### Risks" in str(outcome.fields["detail"])
    if answers[1:2] == [GAPS] and result == "planned":
        assert outcome.fields["gaps"] == [
            {
                "number": 1,
                "cause": "A",
                "gap": "Gap",
                "evidence": "base.txt:1",
                "fix": "Clarify the plan",
                "status": "rejected",
                "reason": "Covered.",
            }
        ]
    if answers[-1] == "review gave no verdict":
        assert "review answer is not valid" in str(outcome.fields["review_failure"])
    if result == "stopped":
        assert project.records() == before
    assert not (directory(repo) / "tree").exists()


@pytest.mark.parametrize("reason", ["open-decision", "contract-change"])
@pytest.mark.parametrize("after_review", [False, True])
def test_explicit_stops(tmp_path: Path, reason: str, after_review: bool) -> None:
    project, repo = world(tmp_path)
    before = project.records()
    stop = (
        "<<< STOP >>>\n"
        + json.dumps({"reason": reason, "question": "Which interface?"})
        + "\n<<< END >>>"
    )
    runner = scripted([reply(), GAPS, stop] if after_review else [stop])
    outcome = run(project, repo, runner)
    assert outcome.fields["reason"] == reason
    assert outcome.fields["detail"] == "Which interface?"
    assert project.records() == before
    assert len(runner.calls) == (3 if after_review else 1)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("Preface", "Changed"),
        ("## Exit criteria\n\ne", "## Exit criteria\n\nChanged"),
        ("## Landing", "## Elsewhere"),
        ("base: main", "base: branch"),
        ("## Provides\n\nAPI", "## Provides\n\nOther"),
        ("## Requires\n\nnone", "## Requires\n\nOther"),
        ("## Approach\n\na", "## Approach\n\n### New heading\n\na"),
        ("## Approach\n\na", "## Approach\n\na\n\n## New heading"),
    ],
)
def test_protected_outline(tmp_path: Path, old: str, new: str) -> None:
    project, repo = world(tmp_path)
    phase = phase_record(project)
    outline = (
        "Preface\n\n" + phase.get("body", "") + "\n## Requires\n\nnone\n\n## Provides\n\nAPI\n"
    )
    project.supersede(phase["id"], body=outline)
    before = project.records()
    runner = scripted([reply(outline=outline.replace(old, new))])
    outcome = run(project, repo, runner)
    assert outcome.fields["reason"] == "contract-change"
    assert len(runner.calls) == 1
    assert project.records() == before


def test_outline_may_change_blank_lines_around_protected_text(tmp_path: Path) -> None:
    project, repo = world(tmp_path)
    phase = phase_record(project)
    body = phase.get("body", "") + "\n## Requires\n\nnone\n\n\n## Provides\n\nAPI\n"
    project.supersede(phase["id"], body=body)
    outline = body.replace("\n\n\n", "\n\n").replace("\n\np\n", "\n\nUpdated problem.\n")
    answer = reply(outline=outline).replace("<<< BLUEPRINT >>>", "\n<<< BLUEPRINT >>>")
    outcome = run(project, repo, scripted([answer, PASS]))
    assert outcome.exit_code == 0
    assert "Updated problem." in phase_record(project).get("body", "")


@pytest.mark.parametrize("role", ["plan", "review"])
@pytest.mark.parametrize("changed_path", ["changed", ".canon/ignored.db"])
def test_job_changes_are_detected_and_removed(tmp_path: Path, role: str, changed_path: str) -> None:
    project, repo = world(tmp_path)
    before = project.records()

    def answer(call: Call) -> str:
        if call.role == role:
            (call.cwd / changed_path).write_text("changed")
        return reply() if call.role == "plan" else PASS

    outcome = run(project, repo, FakeRunner(answer))
    assert outcome.fields["reason"] == "job-failed"
    assert changed_path in str(outcome.fields["detail"])
    assert project.records() == before
    assert not (directory(repo) / "tree").exists()
    assert not (repo / changed_path).exists()


def test_failed_job_has_a_report(tmp_path: Path) -> None:
    project, repo = world(tmp_path)
    before = project.records()
    outcome = run(project, repo, FakeRunner(lambda call: failed("offline")))
    assert outcome.fields["reason"] == "job-failed"
    assert outcome.fields["runners"]
    assert project.records() == before


@pytest.mark.parametrize(
    "changed",
    ["phase", "later", "base", "new-phase", "new-context", "unrelated", "unrelated-phase"],
)
def test_snapshot_changes(tmp_path: Path, changed: str) -> None:
    project, repo = world(tmp_path)
    phase = phase_record(project)
    create(
        project,
        "score:milestone",
        "m",
        {"title": "M", "effort": EFFORT, "ordinal": 1},
        "## Goal\n\nBuild the plan.\n\n## Exit criteria\n\nIt works.",
    )
    outline = phase.get("body", "") + "\n## Requires\n\nnone\n\n## Provides\n\nnone\n"
    phase = project.supersede(
        phase["id"], payload={**phase["payload"], "milestone": "m"}, body=outline
    )["record"]
    later = create(
        project,
        "score:phase",
        "later",
        {"title": "Later", "effort": EFFORT, "ordinal": 2, "milestone": "m"},
        outline,
    )

    def answer(call: Call) -> str:
        if call.role == "review":
            return PASS
        if changed == "phase":
            project.supersede(phase["id"], body=outline.replace("\n\np\n", "\n\nOther problem.\n"))
        if changed == "later":
            project.supersede(
                later["id"], body=outline.replace("## Provides\n\nnone", "## Provides\n\nAPI")
            )
        if changed == "base":
            git(repo, "commit", "--allow-empty", "-qm", "Move main")
        if changed in {"new-phase", "unrelated-phase"}:
            payload: JsonObject = {"title": "New", "effort": EFFORT, "ordinal": 3}
            if changed == "new-phase":
                payload["milestone"] = "m"
            create(project, "score:phase", "new", payload, outline)
        if changed == "new-context":
            create(
                project,
                "composer:component",
                "catalog",
                {"area": "general"},
                "## Responsibility\n\nCatalog",
            )
        if changed == "unrelated":
            create(project, "score:effort", "unrelated", {"goal": "Other", "kind": "deliver"})
        return reply()

    outcome = run(project, repo, FakeRunner(answer))
    if changed in {"unrelated", "unrelated-phase"}:
        assert outcome.result == "planned"
    else:
        assert outcome.fields["reason"] == "records-changed"
        assert current_blueprint_record(project.records(), PHASE) is None
        assert not live_work_items(PHASE, project.records())


def _hold_worktree_lock(repo: Path, ready: Connection) -> None:
    root = directory(repo)
    with ProcessLock.open(root) as lock:
        assert lock.acquire(blocking=False)
        git(repo, "worktree", "add", "--detach", str(root / "tree"), "HEAD")
        (root / "tree" / "old").write_text("left by previous run")
        ready.send(True)
        ready.close()
        parent = multiprocessing.parent_process()
        assert parent is not None
        parent.join()


def test_lock_refuses_a_second_run_and_stale_worktree_is_removed(tmp_path: Path) -> None:
    project, repo = world(tmp_path)
    root = directory(repo)
    root.parent.mkdir(parents=True)
    runner = scripted([reply(), PASS])
    context = multiprocessing.get_context("spawn")
    ready, signal = context.Pipe(duplex=False)
    holder = context.Process(target=_hold_worktree_lock, args=(repo, signal))
    holder.start()
    signal.close()
    try:
        assert ready.poll(10) and ready.recv() is True
        with pytest.raises(plan_write.PlanRefused, match="already being planned"):
            run(project, repo, runner)
        assert not runner.calls
        assert (root / "tree" / "old").exists()
    finally:
        ready.close()
        holder.kill()
        holder.join(timeout=10)
    assert run(project, repo, runner).result == "planned"
    assert not (root / "tree").exists()


def test_existing_legacy_plan_does_not_need_a_landing_section(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, landing=False)
    runner = scripted([])
    assert run(project, repo, runner).result == "already-planned"
    assert not runner.calls


@pytest.mark.parametrize(
    ("flags", "runners"),
    [
        (RunnerFlags(runner="one"), ["one", "one"]),
        (RunnerFlags(prefer=("two",)), ["two", "two"]),
        (RunnerFlags(exclude=("two",)), ["one", "one"]),
    ],
)
def test_runner_flags(tmp_path: Path, flags: RunnerFlags, runners: list[str]) -> None:
    project, repo = world(tmp_path, config=AGENTS)
    runner = scripted([reply(), PASS])
    assert run(project, repo, runner, flags=flags).result == "planned"
    assert [call.model for call in runner.calls] == runners


def test_a_failed_final_operation_rolls_back_the_whole_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo = world(tmp_path)
    outline = phase_record(project).get("body", "").replace("\n\np\n", "\n\nChanged problem.\n")
    before = project.records()
    operations = plan_write._Candidate.operations

    def fail_last(
        candidate: plan_write._Candidate, original: plan_write.Phase
    ) -> Iterator[JsonObject]:
        yield from operations(candidate, original)
        yield {"op": "create", "type": "score:work-item", "subject": "invalid"}

    monkeypatch.setattr(plan_write._Candidate, "operations", fail_last)
    outcome = run(project, repo, scripted([reply(outline=outline), PASS]))
    assert outcome.fields["reason"] == "check-failed"
    assert project.records() == before


def test_unrelated_write_between_check_and_transaction_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo = world(tmp_path)
    apply = Project.apply_at_snapshot
    tokens: list[str] = []

    def race(
        writer: Project,
        operations: Iterable[JsonObject],
        token: str,
    ) -> tuple[Record, ...]:
        if not tokens:
            create(project, "score:effort", "other", {"goal": "Other", "kind": "deliver"})
        tokens.append(token)
        return apply(writer, operations, token)

    monkeypatch.setattr(Project, "apply_at_snapshot", race)
    assert run(project, repo, scripted([reply(), PASS])).result == "planned"
    assert len(set(tokens)) == 2


def _with_shape(project: Project, shape: str) -> str:
    record = phase_record(project)
    body = f"{record.get('body') or ''}\n\n{shape}\n"
    project.update(record["id"], body=body)
    return body


def test_shape_warnings_are_in_the_prompt_and_result_without_an_extra_round(
    tmp_path: Path,
) -> None:
    project, repo = world(tmp_path)
    _with_shape(
        project,
        "## Shape\n\n- Risk: first risk\n- Risk: second risk\n- Size: 3500\n- Files: `module.py`",
    )
    blueprint = V4_BODY.replace(
        "### Local decisions\n\n- none",
        "### Local decisions\n\n- Keep `several-risks`: both risks share one fix",
    )
    runner = scripted([reply(body=blueprint), PASS])

    outcome = run(project, repo, runner)

    assert outcome.result == "planned"
    assert [call.role for call in runner.calls] == ["plan", "review"]
    prompt = runner.calls[0].prompt
    assert "several-risks" in prompt
    assert "size-outside-target" in prompt
    assert "cannot add or change `## Shape`" in prompt
    warnings = outcome.fields["shape_warnings"]
    assert isinstance(warnings, list)
    rows = {row["id"]: row for row in warnings if isinstance(row, dict)}
    assert rows["several-risks"]["reason"] == "both risks share one fix"
    assert "message" in rows["several-risks"]
    assert rows["size-outside-target"]["reason"] is None


@pytest.mark.parametrize("change", ["change", "add"])
def test_plan_write_stops_for_a_shape_change_as_a_contract_change(
    tmp_path: Path, change: str
) -> None:
    project, repo = world(tmp_path)
    shape = "## Shape\n\n- Risk: first risk\n- Size: 1500\n- Files: `module.py`"
    body = _with_shape(project, shape)
    if change == "change":
        outline = body.replace("- Risk: first risk", "- Risk: changed risk")
    else:
        record = project.resolve("score:phase", PHASE)
        project.update(record["id"], body=body.replace(shape, ""))
        outline = body
    before = project.records()
    runner = scripted([reply(outline=outline)])

    outcome = run(project, repo, runner)

    assert outcome.result == "stopped"
    assert outcome.fields["reason"] == "contract-change"
    assert [call.role for call in runner.calls] == ["plan"]
    assert project.records() == before


def test_an_already_planned_result_reports_shape_warnings(tmp_path: Path) -> None:
    project, repo = world(tmp_path)
    _with_shape(
        project, "## Shape\n\n- Risk: first\n- Risk: second\n- Size: 1500\n- Files: `module.py`"
    )
    assert run(project, repo, scripted([reply(), PASS])).result == "planned"
    result = run(project, repo, scripted([]))
    assert result.result == "already-planned"
    rows = result.fields["shape_warnings"]
    assert isinstance(rows, list)
    assert any(isinstance(row, dict) and row["id"] == "several-risks" for row in rows)


def test_documentation() -> None:
    docs = Path(__file__).resolve().parents[2] / "docs"
    workflow = (docs / "workflow.md").read_text()
    assert "orchestra plan write" in workflow
    for reason in (
        "open-decision",
        "contract-change",
        "invalid-answer",
        "check-failed",
        "job-failed",
        "records-changed",
    ):
        assert reason in workflow
    delivery = (docs / "deliver.md").read_text()
    assert "Do not require linear history." in delivery
    assert "with a merge commit" in delivery


@pytest.mark.parametrize("role", ["plan", "review", "revise"])
def test_no_runner_is_terminal_only_for_planning(tmp_path: Path, role: str) -> None:
    from orchestra.stage.deliver.routing import NoRunner

    project, repo = world(tmp_path)

    plans = 0

    def answer(call: Call) -> str:
        nonlocal plans
        if call.role == "plan":
            plans += 1
        if call.role == role or (role == "revise" and plans == 2):
            raise NoRunner("no runner can take the job")
        return GAPS if call.role == "review" else reply()

    result = run(project, repo, FakeRunner(answer))
    if role != "review":
        assert result.fields["reason"] == "no-runner"
    else:
        assert result.result == "planned"
        assert "no runner can take the job" in str(result.fields["review_failure"])

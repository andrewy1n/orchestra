from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from deliver_run_support import (
    REVIEW_PASS,
    Call,
    FakeRunner,
    needs_work,
    start_run,
    write_tasks,
)
from deliver_support import BLUEPRINT_BODY, add_blueprint, git, make_world

from orchestra.canon.project import Project
from orchestra.conductor.agents import AgentResult
from orchestra.conductor.verification.review.tour_evidence import (
    TourEvidenceError,
    read_tour_media,
    record_reviewed_tour,
    reviewed_tour,
)
from orchestra.score.planning.blueprint import TourSpec
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.context import JobFailed, Run
from orchestra.stage.deliver.guard import UnsafeJob
from orchestra.stage.deliver.tour import reported_defects, script_ready
from orchestra.stage.deliver.verify_loop import verify
from orchestra.tools.pinned_code import PIN_ENV

SHOW = "### Demonstrations\n\n- UI `sample`: Show the sample screen.\n\n"
TWO_SHOWS = (
    "### Demonstrations\n\n"
    "- UI `sample`: Show the sample screen.\n"
    "- UI `second`: Show the second screen.\n\n"
)
SCRIPT_PATH = Path(".suite/tour/script.ts")

FAKE = """\
import json
import os
from pathlib import Path
from PIL import Image

out = Path(os.environ["ORCHESTRA_TOUR_OUT"])
revision = os.environ["ORCHESTRA_TOUR_REVISION"]
tree = Path(os.environ["ORCHESTRA_TOUR_TREE"])
fixed = (tree / "ui.txt").is_file() and (tree / "ui.txt").read_text().strip() == "fixed"
fail = {fail} and revision == "head" and not fixed

def image(name, color, width):
    filename = f"sample-{{name}}-{{width}}.png"
    Image.new("RGB", (width, 4), color).save(out / filename)
    return filename

if revision == "base":
    images = [
        {{"name": "home", "width": width, "file": image("home", "red", width)}}
        for width in (390, 1280)
    ]
    scenario = {{"id": "sample", "result": "passed", "clip": "sample.webm", "images": images}}
    (out / "sample.webm").write_bytes(b"base")
elif fail:
    Image.new("RGB", (1280, 4), "red").save(out / "sample-failure.png")
    scenario = {{
        "id": "sample",
        "result": "failed",
        "error": "button missing",
        "screenshot": "sample-failure.png",
        "clip": "sample.webm",
        "images": [{{"name": "home", "width": 1280, "file": image("home", "red", 1280)}}],
    }}
    (out / "sample.webm").write_bytes(b"head")
else:
    images = [
        {{"name": "home", "width": width, "file": image("home", "blue", width)}}
        for width in (390, 1280)
    ]
    scenario = {{"id": "sample", "result": "passed", "clip": "sample.webm", "images": images}}
    (out / "sample.webm").write_bytes(b"head")
(out / "manifest.json").write_text(
    json.dumps({{"revision": revision, "scenarios": [scenario]}})
)
"""

MULTI = """\
import json
import os
from pathlib import Path
from PIL import Image

out = Path(os.environ["ORCHESTRA_TOUR_OUT"])
revision = os.environ["ORCHESTRA_TOUR_REVISION"]
scenarios = []

def image(identifier, width, color):
    filename = f"{identifier}-home-{width}.png"
    Image.new("RGB", (width, 4), color).save(out / filename)
    return filename

for identifier in ("sample", "second"):
    images = [
        {"name": "home", "width": width, "file": image(identifier, width, "red" if revision == "base" else "blue")}
        for width in (390, 1280)
    ]
    scenarios.append(
        {
            "id": identifier,
            "result": "passed",
            "clip": f"{identifier}.webm",
            "images": images,
        }
    )
    (out / f"{identifier}.webm").write_bytes(revision.encode())
(out / "manifest.json").write_text(
    json.dumps({"revision": revision, "scenarios": scenarios})
)
"""


@pytest.fixture(autouse=True)
def _levels_worker_runs_this_checkout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PIN_ENV, raising=False)


def _config(*, fix_retries: int = 2, tag: str | None = None) -> str:
    return f"""
[deliver]
poll_interval_s = 1
fix_retries = {fix_retries}

[checks.clean]
kind = "static"
command = "test ! -e BROKEN"

[checks.capture]
kind = "dynamic"
command = "true"
scope = ["ui/**"]

[checks.review]
kind = "review"
plugin = "review"
gate = "block"

[levels.phase]
trigger = "phase-verify"
budget = 120
checks = ["clean", "review"]

[review.visual]
check = "capture"
output_dir = ".suite/capture"
dashboard_url = "http://localhost:8765"
{f'runner_tag = "{tag}"' if tag else ""}

[review.tour]
command = 'python3 "$ORCHESTRA_TOUR_SCRIPT"'
guide = "guide.md"
timeout = 30

[land]
adapter = "none"
"""


def _agents(*, tagged: bool, tour: bool = True) -> str:
    tags = 'tags = ["vision"]\n' if tagged else ""
    roles = (
        'repair = "base"\nreview = "base"\ntour = "base"\n'
        if tour
        else ('repair = "base"\nreview = "base"\n')
    )
    return (
        '\n[agents]\ntier_order = ["base", "top"]\n'
        '[agents.runners.base]\nadapter = "claude-cli"\nmodel = "base-model"\n'
        f'[agents.runners.top]\nadapter = "claude-cli"\nmodel = "top-model"\n{tags}'
        '[agents.tiers.base]\npool = ["base"]\npolicy = "preference"\n'
        '[agents.tiers.top]\npool = ["top"]\npolicy = "preference"\n'
        '[agents.sizes]\nXS = "base"\nS = "base"\nM = "base"\nL = "base"\nXL = "base"\n'
        f"[agents.roles]\n{roles}"
    )


def _world(
    tmp_path: Path,
    *,
    shows: str | None = SHOW,
    tour_config: bool = True,
    fix_retries: int = 2,
    tag: str | None = None,
    agents: str = "",
) -> tuple[Project, Path]:
    config = _config(fix_retries=fix_retries, tag=tag)
    if not tour_config:
        config = config.replace(
            "[review.tour]\n"
            "command = 'python3 \"$ORCHESTRA_TOUR_SCRIPT\"'\n"
            'guide = "guide.md"\n'
            "timeout = 30\n",
            "",
        )
    project, repo = make_world(tmp_path, blueprint=False, config=config + agents)
    (repo / "guide.md").write_text("Tour guide text for the fake script.\n", encoding="utf-8")
    with (repo / ".gitignore").open("a", encoding="utf-8") as handle:
        handle.write(".suite/\n")
    git(repo, "add", "guide.md", ".gitignore")
    git(repo, "commit", "-qm", "Add tour guide")
    git(repo, "branch", "-M", "main")
    body = BLUEPRINT_BODY
    if shows is not None:
        body = body.replace("### Non-goals", f"{shows}### Non-goals")
    add_blueprint(project, body)
    return project, repo


def _tour_names(prompt: str) -> list[str]:
    return re.findall(r"^### `([^`]+)`:", prompt, re.MULTILINE)


def _tour_review(prompt: str, base: str = REVIEW_PASS) -> str:
    names = ", ".join(_tour_names(prompt))
    return base.replace(
        "  conflicts: none\n", f"  conflicts: none\n  tour: {names} seen as described\n"
    )


def _run(
    project: Project,
    repo: Path,
    behave: Callable[[Call], str | AgentResult | None],
) -> tuple[FakeRunner, Run]:
    runner = FakeRunner(behave)
    run = start_run(project, repo, runner)
    assert build(run) is None
    return runner, run


def _script_runner(
    script: str,
    *,
    review: Callable[[str], str] | None = None,
    after_error: Callable[[Call], str] | None = None,
) -> Callable[[Call], str | None]:
    def behave(call: Call) -> str | None:
        if call.role == "tour":
            path = call.cwd / SCRIPT_PATH
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(script, encoding="utf-8")
            if "## Tour run error" in call.prompt and after_error is not None:
                return after_error(call)
            return "script written"
        if call.role == "review":
            reply = review or _tour_review
            return reply(call.prompt)
        write_tasks(call)
        return None

    return behave


def _review_bodies(project: Project) -> list[str]:
    return [
        str(record.get("body") or "")
        for record in project.list("tuner:check-run")
        if record["payload"]["check"] == "review"
    ]


def test_verify_writes_the_tour_then_runs_it_before_the_review(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    runner, run = _run(
        project,
        repo,
        _script_runner(FAKE.format(fail="False")),
    )

    assert verify(run) is None

    assert runner.roles() == ["build", "tour", "review"]
    tour_call = next(call for call in runner.calls if call.role == "tour")
    assert "Show the sample screen." in tour_call.prompt
    assert "`sample`" in tour_call.prompt
    assert "`git diff " in tour_call.prompt
    assert "guide.md" in tour_call.prompt
    assert "Tour guide text for the fake script." in tour_call.prompt
    assert ".suite/tour/script.ts" in tour_call.prompt
    head = git(run.ready.place.worktree, "rev-parse", "HEAD")
    manifest = read_tour_media(run.progress.directory, head)
    assert manifest is not None
    assert manifest.scenarios[0].id == "sample"
    assert reviewed_tour(run.progress.directory, head) == manifest.digest
    prompt = runner.calls[-1].prompt
    assert "## Phase tour" in prompt
    assert "Script: `.suite/tour/script.ts`" in prompt
    assert "### `sample`: Show the sample screen." in prompt
    assert ".suite/tour-head/sample-home-1280.png" in prompt
    assert ".suite/tour-base/sample-home-1280-before.png" in prompt
    assert "tour: sample" in _review_bodies(project)[0]

    assert verify(run) is None
    assert runner.roles() == ["build", "tour", "review"]


def test_retry_after_script_error_asks_the_tour_job_and_reuses_the_script_after_repair(
    tmp_path: Path,
) -> None:
    project, repo = _world(tmp_path)
    tour_calls = 0
    reviewed = False

    def after_error(call: Call) -> str:
        assert "button missing" in call.prompt
        assert "sample-failure.png" in call.prompt
        return "fixed the script"

    def behave(call: Call) -> str | AgentResult | None:
        nonlocal reviewed, tour_calls
        if call.role == "tour":
            tour_calls += 1
            path = call.cwd / SCRIPT_PATH
            path.parent.mkdir(parents=True, exist_ok=True)
            if tour_calls == 1:
                path.write_text(FAKE.format(fail="True"), encoding="utf-8")
                return "wrote script"
            if "## Tour run error" not in call.prompt:
                return "reused script"
            path.write_text(FAKE.format(fail="False"), encoding="utf-8")
            return after_error(call)
        if call.role == "review":
            if not reviewed:
                reviewed = True
                return _tour_review(call.prompt, needs_work())
            return _tour_review(call.prompt)
        if call.role == "repair":
            (call.cwd / "ui.txt").write_text("fixed\n", encoding="utf-8")
            return "repaired"
        write_tasks(call)
        return None

    runner, run = _run(project, repo, behave)

    assert verify(run) is None
    assert runner.roles() == ["build", "tour", "tour", "review", "repair", "review"]
    assert tour_calls == 2
    review_prompts = [call.prompt for call in runner.calls if call.role == "review"]
    assert "## Phase tour" in review_prompts[0]
    assert "## Phase tour" in review_prompts[1]


def test_a_ui_defect_report_is_kept_for_the_review_and_cleared_at_the_new_head(
    tmp_path: Path,
) -> None:
    project, repo = _world(tmp_path)
    tour_calls = 0

    def behave(call: Call) -> str | AgentResult | None:
        nonlocal tour_calls
        if call.role == "tour":
            tour_calls += 1
            path = call.cwd / SCRIPT_PATH
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(FAKE.format(fail="True"), encoding="utf-8")
            if "## Tour run error" in call.prompt:
                return "UI-DEFECT `sample`: the button is missing from the header"
            return "wrote script"
        if call.role == "review":
            prompt = call.prompt
            if "\n- reported UI defect:" in prompt:
                finding = (
                    "verdict: NEEDS_WORK\nfindings:\n"
                    "  - task: sample\n    kind: visual-defect\n"
                    "    expected: the header shows the button\n"
                    "    observed: the button is missing\n"
                    "    severity: major\n    blocking: true\n"
                    "    requirement: R1\n    trigger: open the sample screen\n"
                    "    consequence: the user cannot use the button\n"
                    "    locations: ui.txt:1\n"
                )
                integration = (
                    "integration:\n  interfaces: a\n  assumptions: b\n  invariants: c\n"
                    "  conflicts: none\n  tour: sample shows the missing button\n"
                )
                return finding + integration
            return _tour_review(prompt)
        if call.role == "repair":
            (call.cwd / "ui.txt").write_text("fixed\n", encoding="utf-8")
            return "repaired"
        write_tasks(call)
        return None

    runner, run = _run(project, repo, behave)

    assert verify(run) is None
    assert tour_calls == 2
    assert runner.roles() == ["build", "tour", "tour", "review", "repair", "review"]
    first_review = next(call.prompt for call in runner.calls if call.role == "review")
    assert "reported UI defect: the button is missing from the header" in first_review
    assert "button missing" in first_review
    assert ".suite/tour-head/sample-failure.png" in first_review
    last_review = [call.prompt for call in runner.calls if call.role == "review"][-1]
    assert "\n- reported UI defect:" not in last_review
    bodies = _review_bodies(project)
    assert any(body.startswith("verdict: NEEDS_WORK") for body in bodies)
    assert any(body.startswith("verdict: PASS") for body in bodies)


def test_a_script_error_after_the_last_attempt_stops_and_names_the_scenario(
    tmp_path: Path,
) -> None:
    project, repo = _world(tmp_path, fix_retries=1)
    runner, run = _run(
        project,
        repo,
        _script_runner(
            FAKE.format(fail="True"),
            review=_tour_review,
        ),
    )

    with pytest.raises(JobFailed, match="sample"):
        verify(run)

    assert runner.roles() == ["build", "tour", "tour"]
    assert _review_bodies(project) == []


def test_an_invalid_ui_defect_report_counts_as_a_failed_attempt(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, fix_retries=1)
    runner, run = _run(
        project,
        repo,
        _script_runner(
            FAKE.format(fail="True"),
            review=_tour_review,
            after_error=lambda _call: "UI-DEFECT `second`: not the failing scenario",
        ),
    )

    with pytest.raises(JobFailed, match="sample"):
        verify(run)

    assert runner.roles() == ["build", "tour", "tour"]
    assert _review_bodies(project) == []


def test_an_invalid_ui_defect_from_the_first_job_on_a_passing_head_counts_as_failed(
    tmp_path: Path,
) -> None:
    project, repo = _world(tmp_path, fix_retries=1)
    tour_calls = 0

    def behave(call: Call) -> str | AgentResult | None:
        nonlocal tour_calls
        if call.role == "tour":
            tour_calls += 1
            path = call.cwd / SCRIPT_PATH
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(FAKE.format(fail="False"), encoding="utf-8")
            return "UI-DEFECT `sample`: the screen is broken"
        if call.role == "review":
            return _tour_review(call.prompt)
        write_tasks(call)
        return None

    runner, run = _run(project, repo, behave)

    with pytest.raises(JobFailed, match="sample"):
        verify(run)

    assert tour_calls == 2
    assert runner.roles() == ["build", "tour", "tour"]
    assert _review_bodies(project) == []


def test_an_invalid_ui_defect_from_a_fix_job_on_a_passing_head_counts_as_failed(
    tmp_path: Path,
) -> None:
    project, repo = _world(tmp_path, fix_retries=1)
    tour_calls = 0

    def behave(call: Call) -> str | AgentResult | None:
        nonlocal tour_calls
        if call.role == "tour":
            tour_calls += 1
            path = call.cwd / SCRIPT_PATH
            path.parent.mkdir(parents=True, exist_ok=True)
            if tour_calls == 1:
                path.write_text(FAKE.format(fail="True"), encoding="utf-8")
                return "wrote script"
            path.write_text(FAKE.format(fail="False"), encoding="utf-8")
            return "UI-DEFECT `second`: not the failing scenario"
        if call.role == "review":
            return _tour_review(call.prompt)
        write_tasks(call)
        return None

    runner, run = _run(project, repo, behave)

    with pytest.raises(JobFailed, match="sample"):
        verify(run)

    assert tour_calls == 2
    assert runner.roles() == ["build", "tour", "tour"]
    assert _review_bodies(project) == []


def test_tracked_or_unignored_changes_by_the_tour_job_raise_unsafe(
    tmp_path: Path,
) -> None:
    project, repo = _world(tmp_path)

    def behave(call: Call) -> str | None:
        if call.role == "tour":
            path = call.cwd / SCRIPT_PATH
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(FAKE.format(fail="False"), encoding="utf-8")
            (call.cwd / "base.txt").write_text("changed\n", encoding="utf-8")
            return "script written"
        if call.role == "review":
            return _tour_review(call.prompt)
        write_tasks(call)
        return None

    _, run = _run(project, repo, behave)

    with pytest.raises(UnsafeJob, match=r"base\.txt"):
        verify(run)


def test_a_blueprint_without_ui_scenarios_starts_no_tour_job(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, shows=None)
    runner, run = _run(project, repo, _script_runner(FAKE.format(fail="False")))

    assert verify(run) is None
    assert runner.roles() == ["build", "review"]
    assert not (run.ready.place.worktree / SCRIPT_PATH).exists()
    assert "\n## Phase tour" not in runner.calls[-1].prompt


def test_ui_scenarios_without_review_tour_stop_the_delivery(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, tour_config=False)
    runner, run = _run(project, repo, _script_runner(FAKE.format(fail="False")))

    with pytest.raises(JobFailed, match=r"review\.tour"):
        verify(run)
    assert runner.roles() == ["build"]


def test_the_tour_job_uses_the_visual_runner_tag(tmp_path: Path) -> None:
    project, repo = _world(
        tmp_path,
        tag="vision",
        agents=_agents(tagged=True),
    )
    runner, run = _run(project, repo, _script_runner(FAKE.format(fail="False")))

    assert verify(run) is None

    tour_call = next(call for call in runner.calls if call.role == "tour")
    assert tour_call.model == "top-model"


def test_a_tagged_tour_needs_a_runner_with_the_tag(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, tag="vision", agents=_agents(tagged=False))
    runner, run = _run(project, repo, _script_runner(FAKE.format(fail="False")))

    with pytest.raises(JobFailed, match="vision"):
        verify(run)
    assert runner.roles() == ["build"]


def test_a_recorded_pass_with_another_tour_digest_does_not_count(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    runner, run = _run(project, repo, _script_runner(FAKE.format(fail="False")))
    assert verify(run) is None
    head = git(run.ready.place.worktree, "rev-parse", "HEAD")
    record_reviewed_tour(run.progress.directory, head, "stale")

    assert verify(run) is None

    assert runner.roles() == ["build", "tour", "review", "review"]
    manifest = read_tour_media(run.progress.directory, head)
    assert manifest is not None
    assert reviewed_tour(run.progress.directory, head) == manifest.digest


@pytest.mark.parametrize("content", ["{", "[]", '{"head": []}', '{"head": {"sample": 1}}'])
def test_a_corrupt_tour_defects_file_is_an_error_that_names_it(
    tmp_path: Path, content: str
) -> None:
    (tmp_path / "tour-defects.json").write_text(content, encoding="utf-8")

    with pytest.raises(TourEvidenceError, match=r"tour-defects\.json"):
        reported_defects(tmp_path, "head")


def test_a_corrupt_tour_script_record_is_an_error_that_names_it(tmp_path: Path) -> None:
    script = tmp_path / SCRIPT_PATH
    script.parent.mkdir(parents=True)
    script.write_text("pass\n", encoding="utf-8")
    (tmp_path / "tour-script.json").write_text("{", encoding="utf-8")

    with pytest.raises(TourEvidenceError, match=r"tour-script\.json"):
        script_ready(tmp_path, tmp_path, TourSpec(scenarios=()))


def test_absent_tour_state_files_are_empty(tmp_path: Path) -> None:
    assert reported_defects(tmp_path, "head") == {}

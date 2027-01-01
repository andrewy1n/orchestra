from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from deliver_run_support import (
    REVIEW_PASS,
    Call,
    listed_images,
    write_tasks,
)
from deliver_support import PHASE, git
from test_tour_delivery import (
    FAKE,
    MULTI,
    SCRIPT_PATH,
    SHOW,
    TWO_SHOWS,
    _review_bodies,
    _run,
    _tour_review,
    _world,
)

from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents import AgentResult
from orchestra.conductor.landing import land
from orchestra.conductor.landing.github_pr import github_client
from orchestra.conductor.landing.tour_media import (
    TourImage,
    TourManifest,
    TourScenario,
)
from orchestra.conductor.verification.review.review_brief import tour_brief
from orchestra.conductor.verification.review.review_round import judge_review
from orchestra.conductor.verification.review.reviewer import (
    render_reviewer_output,
    validate_reviewer_output,
)
from orchestra.conductor.verification.review.tour_evidence import (
    TourEvidenceError,
    record_reviewed_tour,
)
from orchestra.score.planning.blueprint import TourScenario as SpecScenario
from orchestra.score.planning.blueprint import TourSpec
from orchestra.stage.deliver.finish import finish
from orchestra.stage.deliver.verify_loop import verify
from orchestra.tools.pinned_code import PIN_ENV
from tests.conductor.test_review_round import (
    PHASE as UNIT_PHASE,
)
from tests.conductor.test_review_round import (
    _finding,
    _record_fail,
    _repo,
    _review,
)
from tests.deliver.test_deliver_finish import OUTCOME


@pytest.fixture(autouse=True)
def _levels_worker_runs_this_checkout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PIN_ENV, raising=False)


def _manifest() -> TourManifest:
    first = TourScenario(
        id="first",
        sentence="Show the first screen.",
        new=False,
        result="passed",
        error=None,
        screenshot=None,
        clip="first.webm",
        images=(
            TourImage(
                name="home",
                width=1280,
                before="first-home-1280-before.png",
                after="first-home-1280.png",
            ),
        ),
        before_error=None,
    )
    second = TourScenario(
        id="second",
        sentence="Show the second screen.",
        new=False,
        result="failed",
        error="button missing",
        screenshot="second-failure.png",
        clip="second.webm",
        images=(
            TourImage(
                name="home",
                width=1280,
                before="second-home-1280-before.png",
                after="second-home-1280.png",
            ),
        ),
        before_error="old button missing",
    )
    return TourManifest(
        revision="a" * 40,
        base="b" * 40,
        digest="c" * 64,
        script="script.ts",
        scenarios=(first, second),
    )


SPEC = TourSpec(
    (
        SpecScenario("first", "Show the first screen.", False),
        SpecScenario("second", "Show the second screen.", False),
    )
)


def _review_with(tour: str | None, *, findings: str | None = None) -> str:
    line = f"  tour: {tour}\n" if tour is not None else ""
    text = REVIEW_PASS.replace("  conflicts: none\n", f"  conflicts: none\n{line}")
    if findings is not None:
        parsed = text.replace("verdict: PASS\nfindings: []\n", findings)
        return parsed
    return text


def _blocking_review(tour: str = "first, second seen") -> str:
    return (
        "verdict: NEEDS_WORK\nfindings:\n"
        "  - task: second\n"
        "    kind: visual-defect\n"
        "    expected: the second control works\n"
        "    observed: second control is missing\n"
        "    severity: major\n"
        "    blocking: true\n"
        "    requirement: R1\n"
        "    trigger: open the second screen\n"
        "    consequence: the control cannot be used\n"
        "    locations: ui.txt:1\n"
        "integration:\n"
        "  interfaces: a\n  assumptions: b\n  invariants: c\n  conflicts: none\n"
        f"  tour: {tour}\n"
    )


def test_tour_brief_lists_the_script_scenarios_images_errors_and_defects() -> None:
    brief = tour_brief(
        Path("/tmp/work"),
        _manifest(),
        SPEC,
        reported_defects={"second": "the second control is clipped"},
    )

    assert brief.scenarios == ("first", "second")
    assert brief.defects == ("second",)
    section = brief.section
    assert section.startswith("## Phase tour\n")
    assert "Script: `.suite/tour/script.ts`" in section
    assert "### `first`: Show the first screen." in section
    assert "### `second`: Show the second screen." in section
    assert ".suite/tour-head/first-home-1280.png" in section
    assert ".suite/tour-base/first-home-1280-before.png" in section
    assert "merge-base error: old button missing" in section
    assert "reported UI defect: the second control is clipped" in section
    assert ".suite/tour-head/second-failure.png" in section
    assert "Report a visible change in the phase diff that no scenario shows." in section
    assert ".suite/tour-head/first-home-1280.png" in brief.images
    assert ".suite/tour-base/second-home-1280-before.png" in brief.images
    assert ".suite/tour-head/second-failure.png" in brief.images


def test_reviewer_validation_requires_one_tour_line_naming_each_scenario() -> None:
    valid = _review_with("first and second match the blueprint")
    parsed = validate_reviewer_output(valid, tours=("first", "second"))
    assert parsed["integration"].get("tour") == "first and second match the blueprint"
    assert "  tour: first and second match the blueprint\n" in render_reviewer_output(parsed)
    assert "tour" not in validate_reviewer_output(REVIEW_PASS)["integration"]

    with pytest.raises(ValueError, match=r"tour must name every listed scenario; missing: second"):
        validate_reviewer_output(_review_with("first only"), tours=("first", "second"))
    with pytest.raises(ValueError, match="exactly one tour: field"):
        validate_reviewer_output(_review_with(None), tours=("first",))
    with pytest.raises(ValueError, match="exactly one tour: field"):
        validate_reviewer_output(
            _review_with("first").replace("conflicts: none\n", "conflicts: none\n  tour: again\n"),
            tours=("first",),
        )
    with pytest.raises(ValueError, match="tour must not be empty"):
        validate_reviewer_output(_review_with(""), tours=("first",))


def test_reviewer_must_report_a_blocking_finding_for_a_reported_ui_defect() -> None:
    with pytest.raises(ValueError, match="blocking finding for a reported UI defect"):
        validate_reviewer_output(
            _review_with("first and second seen"),
            tours=("first", "second"),
            reported_defects=("second",),
        )
    parsed = validate_reviewer_output(
        _blocking_review(),
        tours=("first", "second"),
        reported_defects=("second",),
    )
    assert parsed["verdict"] == "NEEDS_WORK"
    assert parsed["findings"][0].get("blocking") is True


def test_a_late_finding_for_a_reported_ui_defect_does_not_become_a_follow_up(
    tmp_path: Path,
) -> None:
    project, root, reviewed, head = _repo(tmp_path)
    _record_fail(project, reviewed, _review(_finding(locations="a.py:1")))
    text = _review(_finding(task="task-b", requirement="R2", observed="sample is clipped"))
    text = text.replace("conflicts: c\n", "conflicts: c\n  tour: sample clipped\n")

    _, follow_ups = judge_review(
        project,
        root,
        UNIT_PHASE,
        head,
        text,
        tours=("sample",),
        reported_defects=("sample",),
    )
    assert follow_ups == {}

    _, control = judge_review(project, root, UNIT_PHASE, head, text, tours=("sample",))
    assert control != {}


def test_verify_adds_the_tour_brief_and_requires_every_image_opened(tmp_path: Path) -> None:
    project, repo = _world(tmp_path / "pass", shows=SHOW)
    runner, run = _run(project, repo, _script_runner_pass())

    assert verify(run) is None

    assert runner.roles() == ["build", "tour", "review"]
    prompt = runner.calls[-1].prompt
    assert "## Phase tour" in prompt
    assert "Script: `.suite/tour/script.ts`" in prompt
    assert "### `sample`: Show the sample screen." in prompt
    assert ".suite/tour-head/sample-home-1280.png" in prompt
    assert ".suite/tour-base/sample-home-1280-before.png" in prompt
    assert "(projected)" not in prompt
    assert "tour: sample" in _review_bodies(project)[0]

    def omit_open(call: Call) -> str | AgentResult | None:
        if call.role == "tour":
            return _script_runner_pass()(call)
        if call.role == "review":
            text = _tour_review(call.prompt)
            opened = listed_images(call.prompt)
            return AgentResult("ok", "none", text, "fake", opened_paths=opened[:-1])
        write_tasks(call)
        return None

    project2, repo2 = _world(tmp_path / "unopened", shows=SHOW)
    _, run2 = _run(project2, repo2, omit_open)
    with pytest.raises(ValueError, match="opened_paths must include every listed image"):
        verify(run2)
    assert _review_bodies(project2) == []


def _script_runner_pass(*, script: str = FAKE.format(fail="False")) -> Callable[[Call], str | None]:
    def behave(call: Call) -> str | None:
        if call.role == "tour":
            path = call.cwd / SCRIPT_PATH
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(script, encoding="utf-8")
            return "script written"
        if call.role == "review":
            return _tour_review(call.prompt)
        if call.role == "outcome":
            return OUTCOME
        write_tasks(call)
        return None

    return behave


def test_a_review_that_omits_a_tour_scenario_is_invalid(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, shows=TWO_SHOWS)

    def behave(call: Call) -> str | None:
        if call.role == "tour":
            path = call.cwd / SCRIPT_PATH
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(MULTI, encoding="utf-8")
            return "script written"
        if call.role == "review":
            return _review_with("sample seen")
        write_tasks(call)
        return None

    _, run = _run(project, repo, behave)

    with pytest.raises(ValueError, match=r"tour must name every listed scenario; missing: second"):
        verify(run)
    assert _review_bodies(project) == []


def test_a_review_that_passes_with_a_reported_ui_defect_is_invalid(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, shows=SHOW)

    def behave(call: Call) -> str | None:
        if call.role == "tour":
            path = call.cwd / SCRIPT_PATH
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(FAKE.format(fail="True"), encoding="utf-8")
            if "## Tour run error" in call.prompt:
                return "UI-DEFECT `sample`: the button is missing"
            return "script written"
        if call.role == "review":
            return _tour_review(call.prompt)
        write_tasks(call)
        return None

    runner, run = _run(project, repo, behave)

    with pytest.raises(ValueError, match="blocking finding for a reported UI defect"):
        verify(run)
    assert runner.roles() == ["build", "tour", "tour", "review", "review"]
    assert _review_bodies(project) == []


class _NoPullRequest:
    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"landing touched the pull request host: {name}")


@pytest.mark.parametrize("damage", ["missing", "different"])
def test_a_ready_landing_needs_the_tour_digest_of_the_passing_review(
    tmp_path: Path, damage: str
) -> None:
    project, repo = _world(tmp_path, shows=SHOW)
    runner, run = _run(project, repo, _script_runner_pass())
    tree, log = run.ready.place.worktree, run.progress.directory
    assert verify(run) is None
    head = git(tree, "rev-parse", "HEAD")
    workspace = Workspace.resolve(run.ready.place.repo)
    if damage == "missing":
        shutil.rmtree(log / "tour" / head)
    else:
        record_reviewed_tour(log, head, "drifted")

    with pytest.raises(TourEvidenceError):
        land.land_phase(
            workspace,
            PHASE,
            tree,
            _NoPullRequest(),  # pyright: ignore[reportArgumentType]  # fails on any host call
            base=run.ready.place.base,
            remote="origin",
            poll_interval_s=1,
            timeout_s=10,
            wait_for_ci=False,
            visual_log=log,
        )
    assert not project.list("conductor:proof-packet")

    behave = _script_runner_pass()
    runner.behave = behave
    delivered = finish(run, workspace, github_client, None)

    assert delivered.draft
    assert "tour seal does not hold" in delivered.blocker
    assert "tour" in delivered.blocker
    assert runner.roles()[-1] == "outcome"


def test_a_ready_landing_accepts_a_store_only_descendant_of_the_reviewed_tour(
    tmp_path: Path,
) -> None:
    project, repo = _world(tmp_path, shows=SHOW)
    _, run = _run(project, repo, _script_runner_pass())
    tree = run.ready.place.worktree
    assert verify(run) is None
    reviewed = git(tree, "rev-parse", "HEAD")
    (tree / ".canon").mkdir(exist_ok=True)
    (tree / ".canon" / "note.txt").write_text("store only\n", encoding="utf-8")
    git(tree, "add", "-f", ".canon/note.txt")
    git(tree, "commit", "-qm", "store note")
    assert git(tree, "rev-parse", "HEAD") != reviewed

    delivered = finish(run, Workspace.resolve(run.ready.place.repo), github_client, None)

    assert not delivered.blocked


def test_a_blueprint_without_ui_scenarios_needs_no_tour_seal(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, shows=None)
    _, run = _run(project, repo, _script_runner_pass())
    assert verify(run) is None

    delivered = finish(run, Workspace.resolve(run.ready.place.repo), github_client, None)

    assert not delivered.blocked


PROBE = """\
from pathlib import Path

from demo_probe import run_probe


def present(revision):
    path = Path.cwd() / "a.txt"
    text = path.read_text() if path.exists() else "absent\\n"
    return dict(
        title="Greeting file",
        short="a.txt",
        trigger="read a.txt",
        summary=text.strip(),
        files=["a.txt"],
        kind="text",
        output=text,
    )


run_probe({"present": present})
"""


def test_demonstrations_and_tour_remain_separate_evidence(tmp_path: Path) -> None:
    shows = (
        "### Demonstrations\n\n"
        "- Probe: `probe.py`\n"
        "- `present`: Report the greeting file\n"
        "- UI `sample`: Show the sample screen.\n\n"
    )
    project, repo = _world(tmp_path, shows=shows)
    (repo / "probe.py").write_text(PROBE, encoding="utf-8")
    git(repo, "add", "probe.py")
    git(repo, "commit", "-qm", "Add probe")
    git(repo, "branch", "-M", "main")
    seen: list[str] = []

    def behave(call: Call) -> str | None:
        if call.role == "tour":
            path = call.cwd / SCRIPT_PATH
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(FAKE.format(fail="False"), encoding="utf-8")
            return "script written"
        if call.role == "review":
            seen.append(call.prompt)
            return (
                "verdict: PASS\nfindings: []\nintegration:\n"
                "  interfaces: a\n  assumptions: b\n  invariants: c\n"
                "  conflicts: none\n  demo: present changed from absent to a\n"
                "  tour: sample changed to blue\n"
            )
        write_tasks(call)
        return None

    _, run = _run(project, repo, behave)

    assert verify(run) is None
    prompt = seen[0]
    assert "## Captured demonstrations" in prompt
    assert "## Phase tour" in prompt
    head = git(run.ready.place.worktree, "rev-parse", "HEAD")
    assert (run.progress.directory / "demo" / head / "manifest.json").is_file()
    assert (run.progress.directory / "tour" / head / "manifest.json").is_file()

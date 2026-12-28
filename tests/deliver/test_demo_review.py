from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from deliver_run_support import REVIEW_PASS, Call, FakeRunner, start_run, write_tasks
from deliver_support import BLUEPRINT_BODY, PHASE, add_blueprint, git, make_world

from orchestra.canon.project import Project
from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents import AgentResult
from orchestra.conductor.landing import land
from orchestra.conductor.landing.demo_media import DemoManifest, DemoScenario, read_demo_media
from orchestra.conductor.landing.github_pr import github_client
from orchestra.conductor.verification.review.demo_evidence import (
    DemoEvidenceError,
    record_reviewed_demo,
    reviewed_demo,
    verify_demo_seal,
)
from orchestra.conductor.verification.review.review_brief import demo_brief
from orchestra.conductor.verification.review.reviewer import (
    parse_recorded_review,
    render_reviewer_output,
    validate_reviewer_output,
)
from orchestra.score.planning.blueprint import DemoSpec
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.context import JobFailed, Run
from orchestra.stage.deliver.finish import finish
from orchestra.stage.deliver.verify_loop import verify
from orchestra.tools.pinned_code import PIN_ENV
from tests.deliver.test_deliver_finish import CONFIG, OUTCOME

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
DEMONSTRATIONS = (
    "### Demonstrations\n\n- Probe: `probe.py`\n- `present`: Report the greeting file\n\n"
)
SPEC = DemoSpec("probe.py", (("first", "First result"), ("second", "Second result")))


@pytest.fixture(autouse=True)
def _levels_worker_runs_this_checkout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PIN_ENV, raising=False)


def _scenario(identifier: str, before: str, after: str) -> DemoScenario:
    return DemoScenario(
        id=identifier,
        title=f"Title {identifier}",
        short="short",
        trigger=f"trigger {identifier}",
        summary_before=f"was {identifier}",
        summary_after=f"now {identifier}",
        changed=before != after,
        kind="text",
        before=before,
        after=after,
        files=("pkg/mod.py",),
    )


def _manifest() -> DemoManifest:
    return DemoManifest(
        revision="a" * 40,
        base="b" * 40,
        digest="c" * 64,
        probe="probe.py",
        scenarios=(
            _scenario("first", "old\n", "x" * 2000),
            _scenario("second", "same\n", "same\n"),
        ),
    )


def _review_with(demo: str | None) -> str:
    line = f"  demo: {demo}\n" if demo is not None else ""
    return REVIEW_PASS.replace("  conflicts: none\n", f"  conflicts: none\n{line}")


def test_demo_brief_and_reviewer_validation_accept_complete_demo_line(tmp_path: Path) -> None:
    brief = demo_brief(tmp_path, _manifest(), SPEC)

    assert brief.scenarios == ("first", "second")
    section = brief.section
    assert section.startswith("## Captured demonstrations\n")
    assert "Probe: `probe.py`" in section
    assert "- `first`: First result" in section
    assert "- `second`: Second result" in section
    assert "- before: was first" in section
    assert "- after: now first" in section
    assert "- changed: yes" in section
    assert "- changed: no" in section
    assert "- files: `pkg/mod.py`" in section
    assert "x" * 1500 in section
    assert "x" * 1501 not in section

    text = _review_with("first changed as planned; second is unchanged")
    parsed = validate_reviewer_output(text, demos=brief.scenarios)
    assert parsed["integration"].get("demo") == "first changed as planned; second is unchanged"
    assert "  demo: first changed as planned; second is unchanged\n" in render_reviewer_output(
        parsed
    )
    assert "demo" not in validate_reviewer_output(_review_with(None))["integration"]


def test_reviewer_validation_rejects_missing_scenario_in_demo_line() -> None:
    with pytest.raises(ValueError, match=r"demo must name every listed scenario; missing: second"):
        validate_reviewer_output(_review_with("first only"), demos=("first", "second"))
    with pytest.raises(ValueError, match="exactly one demo: field"):
        validate_reviewer_output(_review_with(None), demos=("first",))
    with pytest.raises(ValueError, match="exactly one demo: field"):
        validate_reviewer_output(
            _review_with("first").replace("conflicts: none\n", "conflicts: none\n  demo: again\n")
        )
    with pytest.raises(ValueError, match="demo must not be empty"):
        validate_reviewer_output(_review_with(""), demos=("first",))


def _reviewer(omit: str | None = None) -> Callable[[Call], str | AgentResult | None]:
    def behave(call: Call) -> str | AgentResult | None:
        if call.role == "review":
            if "\n## Captured demonstrations" not in call.prompt:
                return REVIEW_PASS
            seen = re.findall(r"^### `([^`]+)`", call.prompt, re.MULTILINE)
            named = ", ".join(name for name in seen if name != omit)
            return _review_with(f"{named} read as planned")
        if call.role == "outcome":
            return OUTCOME
        write_tasks(call)
        return None

    return behave


def _built(
    tmp_path: Path,
    behave: Callable[[Call], str | AgentResult | None],
    *,
    declared: bool = True,
    probe: str = PROBE,
) -> tuple[Project, Run, FakeRunner]:
    project, repo = make_world(tmp_path, blueprint=False, config=CONFIG)
    body = BLUEPRINT_BODY
    if declared:
        body = body.replace("### Non-goals", f"{DEMONSTRATIONS}### Non-goals")
    add_blueprint(project, body)
    (repo / "probe.py").write_text(probe, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "probe")
    runner = FakeRunner(behave)
    run = start_run(project, repo, runner)
    assert build(run) is None
    return project, run, runner


def _review_bodies(project: Project) -> list[str]:
    return [
        str(record.get("body") or "")
        for record in project.list("tuner:check-run")
        if record["payload"]["check"] == "review"
    ]


def test_verify_loop_captures_demo_re_reviews_on_drift_and_skips_when_undeclared(
    tmp_path: Path,
) -> None:
    project, run, runner = _built(tmp_path / "declared", _reviewer())
    tree, log = run.ready.place.worktree, run.progress.directory

    assert verify(run) is None

    head = git(tree, "rev-parse", "HEAD")
    prompt = runner.calls[-1].prompt
    assert "\n## Captured demonstrations" in prompt
    assert "Probe: `probe.py`" in prompt
    assert "- `present`: Report the greeting file" in prompt
    manifest = read_demo_media(log, head)
    assert manifest is not None
    (scenario,) = manifest.scenarios
    assert (scenario.id, scenario.changed) == ("present", True)
    assert scenario.before == "absent\n"
    assert scenario.after == "a\n"
    assert reviewed_demo(log, head) == manifest.digest
    (body,) = _review_bodies(project)
    assert "present" in parse_recorded_review(body)["integration"].get("demo", "")
    assert runner.roles() == ["build", "review"]

    assert verify(run) is None
    assert runner.roles() == ["build", "review"]

    record_reviewed_demo(log, head, "stale")
    assert verify(run) is None
    assert runner.roles() == ["build", "review", "review"]
    assert reviewed_demo(log, head) == manifest.digest
    verify_demo_seal(log, head)

    plain_project, plain, plain_runner = _built(tmp_path / "plain", _reviewer(), declared=False)
    assert verify(plain) is None
    assert plain_runner.roles() == ["build", "review"]
    assert "\n## Captured demonstrations" not in plain_runner.calls[-1].prompt
    assert not (plain.progress.directory / "demo").exists()
    assert not (plain.progress.directory / "demo-review.json").exists()
    assert len(_review_bodies(plain_project)) == 1


def test_a_review_that_omits_the_scenario_is_invalid_and_leaves_no_reviewed_demo(
    tmp_path: Path,
) -> None:
    project, run, _ = _built(tmp_path, _reviewer(omit="present"))

    with pytest.raises(ValueError, match=r"demo must name every listed scenario"):
        verify(run)

    head = git(run.ready.place.worktree, "rev-parse", "HEAD")
    assert _review_bodies(project) == []
    assert reviewed_demo(run.progress.directory, head) is None


def test_a_failing_probe_stops_the_review_before_any_review_job(tmp_path: Path) -> None:
    project, run, runner = _built(tmp_path, _reviewer(), probe="raise SystemExit('probe broke')\n")

    with pytest.raises(JobFailed, match=r"demo review at .*probe broke"):
        verify(run)

    assert runner.roles() == ["build"]
    assert _review_bodies(project) == []


def test_ready_landing_accepts_store_only_descendant_of_reviewed_demo(tmp_path: Path) -> None:
    _, run, runner = _built(tmp_path, _reviewer())
    tree = run.ready.place.worktree
    assert verify(run) is None
    reviewed = git(tree, "rev-parse", "HEAD")
    (tree / ".canon").mkdir(exist_ok=True)
    (tree / ".canon" / "note.txt").write_text("store only\n", encoding="utf-8")
    git(tree, "add", "-f", ".canon/note.txt")
    git(tree, "commit", "-qm", "store note")
    assert git(tree, "rev-parse", "HEAD") != reviewed
    assert read_demo_media(run.progress.directory, git(tree, "rev-parse", "HEAD")) is None

    delivered = finish(run, Workspace.resolve(run.ready.place.repo), github_client, None)

    assert not delivered.blocked
    assert runner.roles() == ["build", "review", "outcome"]
    verify_demo_seal(run.progress.directory, reviewed)


class _NoPullRequest:
    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"landing touched the pull request host: {name}")


def test_demo_seal_drift_blocks_standalone_land_and_opens_draft_in_deliver_finish(
    tmp_path: Path,
) -> None:
    project, run, _ = _built(tmp_path, _reviewer())
    tree, log = run.ready.place.worktree, run.progress.directory
    assert verify(run) is None
    head = git(tree, "rev-parse", "HEAD")
    record_reviewed_demo(log, head, "drifted")
    workspace = Workspace.resolve(run.ready.place.repo)

    with pytest.raises(DemoEvidenceError, match="digest does not match"):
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

    delivered = finish(run, workspace, github_client, None)

    assert delivered.draft
    assert "the demonstration seal does not hold" in delivered.blocker
    assert "digest does not match" in delivered.blocker

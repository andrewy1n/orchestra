from __future__ import annotations

import json
import re
import shlex
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from deliver_run_support import Call, FakeRunner, listed_images, needs_work, start_run, write_tasks
from deliver_support import git, make_world
from PIL import Image

from orchestra import cli
from orchestra.canon.project import Project
from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents import AgentResult
from orchestra.conductor.landing.github_pr import github_client
from orchestra.conductor.landing.visual_report import find_visual_report
from orchestra.conductor.verification.review.reviewer import (
    parse_recorded_review,
    validate_reviewer_output,
)
from orchestra.conductor.verification.review.visual_evidence import (
    VisualEvidenceError,
    reviewed_images,
)
from orchestra.stage.deliver import Delivered
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.context import JobFailed, Run
from orchestra.stage.deliver.finish import finish
from orchestra.stage.deliver.verify_loop import verify
from orchestra.tools.pinned_code import PIN_ENV
from tests.deliver.test_deliver_finish import OUTCOME


@pytest.fixture(autouse=True)
def _levels_worker_runs_this_checkout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PIN_ENV, raising=False)


STALE = "0" * 40
SCREENS = ("changed-1280.png", "changed-390.png", "new-1280.png", "new-390.png")
REMOVED = ("changed-1280.png", "changed-390.png")
PASS = "verdict: PASS\nfindings: []\nintegration:\n  interfaces: a\n  assumptions: b\n  invariants: c\n  conflicts: none\n"

CAPTURE = """set -eu
echo "$(git rev-parse HEAD)" >> CALLS
if [ -e a.txt ]; then set=head; else set=base; fi
if [ "$set" = base ] && [ FAIL_BASE = 1 ]; then
  echo "capture unavailable" >&2
  exit 3
fi
if [ -e .suite/FAIL_CAPTURE ] && [ ! -e greeting.txt ]; then
  if [ -e .suite/FAIL_CAPTURE_WRITE ]; then
    rm -rf .suite/capture
    mkdir -p .suite/capture
    cp templates/$set/*.png .suite/capture/
    echo video > .suite/capture/walkthrough.webm
    revision=$(git rev-parse HEAD)
    sed "s/REVISION/$revision/" templates/$set/manifest.json > .suite/capture/manifest.json
  fi
  echo "capture failed" >&2
  exit 1
fi
rm -rf .suite/capture
mkdir -p .suite/capture
cp templates/$set/*.png .suite/capture/
echo video > .suite/capture/walkthrough.webm
revision=$(git rev-parse HEAD)
if [ "${1:-}" = stale ]; then revision=STALE; fi
sed "s/REVISION/$revision/" templates/$set/manifest.json > .suite/capture/manifest.json
"""


def _config(
    *,
    scope: str = "a.txt",
    mode: str = "",
    tag: str | None = None,
    capture_gate: str = "surface",
) -> str:
    return f"""
[deliver]
poll_interval_s = 1

[checks.clean]
kind = "static"
command = "test ! -e BROKEN"

[checks.capture]
kind = "dynamic"
command = "sh capture.sh {mode}"
disposition = "{capture_gate}"
scope = ["{scope}"]

[checks.review]
kind = "review"
plugin = "review"
gate = "block"

[levels.phase]
trigger = "phase-verify"
budget = 120
checks = ["clean", "capture", "review"]

[review.visual]
check = "capture"
output_dir = ".suite/capture"
dashboard_url = "http://localhost:8765"
{f'runner_tag = "{tag}"' if tag else ""}
"""


def _agents(*, tagged: bool) -> str:
    tags = 'tags = ["vision"]\n' if tagged else ""
    return (
        '\n[agents]\ntier_order = ["base", "top"]\n'
        '[agents.runners.base]\nadapter = "claude-cli"\nmodel = "base-model"\n'
        f'[agents.runners.top]\nadapter = "claude-cli"\nmodel = "top-model"\n{tags}'
        '[agents.tiers.base]\npool = ["base"]\npolicy = "preference"\n'
        '[agents.tiers.top]\npool = ["top"]\npolicy = "preference"\n'
        '[agents.sizes]\nXS = "base"\nS = "base"\nM = "base"\nL = "base"\nXL = "base"\n'
        '[agents.roles]\nrepair = "base"\nreview = "base"\n'
    )


def _write_set(path: Path, screens: dict[str, str]) -> None:
    path.mkdir(parents=True)
    names: list[str] = []
    for screen, color in screens.items():
        for width in (390, 1280):
            name = f"{screen}-{width}.png"
            with Image.new("RGB", (width, 1), color) as image:
                image.save(path / name)
            names.append(name)
    (path / "manifest.json").write_text(
        json.dumps(
            {
                "revision": "REVISION",
                "images": names,
                "video": "walkthrough.webm",
                "chapters": [
                    {"screen": name.removesuffix("-390.png"), "start": index * 2}
                    for index, name in enumerate(
                        name for name in names if name.endswith("-390.png")
                    )
                ],
            }
        ),
        encoding="utf-8",
    )


def _built(
    tmp_path: Path,
    behave: Callable[[Call], str | AgentResult | None],
    config: str,
    *,
    fail_base: bool = False,
    head_screens: dict[str, str] | None = None,
) -> tuple[Project, Run, FakeRunner, Path]:
    project, repo = make_world(tmp_path, config=config)
    calls = tmp_path / "calls"
    _write_set(repo / "templates" / "base", {"equal": "red", "changed": "blue"})
    _write_set(
        repo / "templates" / "head",
        head_screens or {"equal": "red", "changed": "red", "new": "red"},
    )
    script = (
        CAPTURE.replace("CALLS", shlex.quote(str(calls)))
        .replace("FAIL_BASE", "1" if fail_base else "0")
        .replace("STALE", STALE)
    )
    (repo / "capture.sh").write_text(script, encoding="utf-8")
    with (repo / ".gitignore").open("a", encoding="utf-8") as handle:
        handle.write(".suite/\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "capture")
    runner = FakeRunner(behave)
    run = start_run(project, repo, runner)
    assert build(run) is None
    return project, run, runner, calls


def _listed(prompt: str) -> list[str]:
    return re.findall(r"^- `([^`]+\.png)`$", prompt, re.MULTILINE)


def _reviewer(*replies: str, omit: str | None = None) -> Callable[[Call], str | None]:
    queue = list(replies or (PASS,))

    def behave(call: Call) -> str | None:
        if call.role == "review":
            reply = queue.pop(0) if len(queue) > 1 else queue[0]
            names = [name for name in _listed(call.prompt) if name != omit]
            if "\n## Visual evidence" not in call.prompt:
                return reply
            seen = f"{', '.join(names) or 'no screen changed;'} render cleanly"
            return reply.replace("  conflicts: none\n", f"  conflicts: none\n  visual: {seen}\n")
        if call.role == "repair":
            (call.cwd / "greeting.txt").write_text("hi\n")
            return None
        write_tasks(call)
        return None

    return behave


def _runs(calls: Path) -> list[str]:
    return calls.read_text(encoding="utf-8").splitlines()


def _review_bodies(project: Project) -> list[str]:
    return [
        str(record.get("body") or "")
        for record in project.list("tuner:check-run")
        if record["payload"]["check"] == "review"
    ]


def test_the_review_lists_changed_screens_with_their_before_images(tmp_path: Path) -> None:
    project, run, runner, calls = _built(tmp_path, _reviewer(), _config())
    tree = run.ready.place.worktree

    assert verify(run) is None

    prompt = runner.calls[-1].prompt
    assert _listed(prompt) == list(SCREENS)
    assert "equal-390.png" not in prompt
    assert "  - after: `.suite/capture-head/changed-1280.png`" in prompt
    assert "  - before: `.suite/capture-base/changed-1280.png`" in prompt
    assert "  - before: none, new screen, the merge base has no image" in prompt
    assert sorted(path.name for path in (tree / ".suite/capture-base").iterdir()) == [
        "changed-1280.png",
        "changed-390.png",
    ]
    with Image.open(tree / ".suite/capture-base/changed-390.png") as before:
        assert before.getpixel((0, 0)) == (0, 0, 255)
    (body,) = _review_bodies(project)
    visual = parse_recorded_review(body)["integration"].get("visual", "")
    assert all(screen in visual for screen in SCREENS)
    assert len(_runs(calls)) == 2


def test_the_review_lists_a_removed_screen_with_its_before_image(tmp_path: Path) -> None:
    project, run, runner, _ = _built(
        tmp_path, _reviewer(), _config(), head_screens={"equal": "red", "new": "red"}
    )
    tree = run.ready.place.worktree

    assert verify(run) is None

    prompt = runner.calls[-1].prompt
    assert _listed(prompt) == ["new-1280.png", "new-390.png", *REMOVED]
    assert "For each removed image, say whether the removal is intended and why." in prompt
    assert "A removal is not a failure by itself. Do not report it as a finding." in prompt
    for name in REMOVED:
        staged = f".suite/capture-base/{name}"
        assert (
            f"- `{name}`\n  - before: `{staged}`\n  - after: none, the head capture has no image"
            in prompt
        )
        with Image.open(tree / staged) as before:
            assert before.getpixel((0, 0)) == (0, 0, 255)
    (body,) = _review_bodies(project)
    visual = parse_recorded_review(body)["integration"].get("visual", "")
    assert all(name in visual for name in REMOVED)


def test_a_removal_with_no_changed_screen_still_lists_the_removed_screen(tmp_path: Path) -> None:
    _, run, runner, _ = _built(tmp_path, _reviewer(), _config(), head_screens={"equal": "red"})

    assert verify(run) is None

    prompt = runner.calls[-1].prompt
    assert "No rendered screen differs" not in prompt
    assert "Report a visible defect" not in prompt
    assert _listed(prompt) == list(REMOVED)
    assert not (run.ready.place.worktree / ".suite/capture-head").exists()


def test_a_removed_screen_does_not_stop_the_delivery(tmp_path: Path) -> None:
    project, run, runner, _ = _built(
        tmp_path, _reviewer(), _config(), head_screens={"equal": "red"}
    )

    assert verify(run) is None

    assert runner.roles() == ["build", "review"]
    assert not project.list("tuner:finding")


def test_a_review_that_omits_a_removed_screen_is_invalid(tmp_path: Path) -> None:
    project, run, _, _ = _built(
        tmp_path, _reviewer(omit=REMOVED[1]), _config(), head_screens={"equal": "red"}
    )

    with pytest.raises(
        ValueError, match=r"visual must name every listed screen; missing: changed-390\.png"
    ):
        verify(run)

    assert _review_bodies(project) == []


def _replace_capture(tree: Path, screens: dict[str, str]) -> None:
    capture = tree / ".suite/capture"
    shutil.rmtree(capture)
    _write_set(capture, screens)
    (capture / "walkthrough.webm").write_bytes(b"video")
    manifest = capture / "manifest.json"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace("REVISION", git(tree, "rev-parse", "HEAD")),
        encoding="utf-8",
    )


def test_a_pass_recorded_before_the_removal_does_not_cover_it(tmp_path: Path) -> None:
    _, run, runner, calls = _built(
        tmp_path, _reviewer(), _config(), head_screens={"equal": "red", "changed": "blue"}
    )
    assert verify(run) is None
    assert runner.roles() == ["build", "review"]
    _replace_capture(run.ready.place.worktree, {"equal": "red"})

    assert verify(run) is None

    assert runner.roles() == ["build", "review", "review"]
    assert len(_runs(calls)) == 2
    assert _listed(runner.calls[-1].prompt) == list(REMOVED)


def test_absent_output_runs_the_capture_check_once_through_the_levels(tmp_path: Path) -> None:
    _, run, runner, calls = _built(tmp_path, _reviewer(), _config())
    tree = run.ready.place.worktree
    assert not (tree / ".suite/capture").exists()

    assert verify(run) is None

    head = git(tree, "rev-parse", "HEAD")
    assert _runs(calls).count(head) == 1
    assert runner.roles() == ["build", "review"]
    assert json.loads((tree / ".suite/capture/manifest.json").read_text())["revision"] == head


def test_a_stale_manifest_is_replaced_by_one_capture_run(tmp_path: Path) -> None:
    _, run, _, calls = _built(tmp_path, _reviewer(), _config())
    tree = run.ready.place.worktree
    _write_set(tree / ".suite/capture", {"changed": "red"})
    manifest = tree / ".suite/capture/manifest.json"
    manifest.write_text(manifest.read_text().replace("REVISION", STALE))
    (tree / ".suite/capture/walkthrough.webm").write_bytes(b"video")

    assert verify(run) is None

    head = git(tree, "rev-parse", "HEAD")
    assert _runs(calls).count(head) == 1


def _drop_capture(tree: Path) -> None:
    capture = tree / ".suite/capture"
    for path in capture.iterdir():
        path.unlink()
    capture.rmdir()


def test_a_blocking_capture_retry_enters_repair_even_when_the_manifest_is_valid(
    tmp_path: Path,
) -> None:
    project, run, runner, _ = _built(
        tmp_path, _reviewer(PASS, omit="new-390.png"), _config(capture_gate="block")
    )
    tree = run.ready.place.worktree
    with pytest.raises(ValueError, match=r"visual must name every listed screen"):
        verify(run)
    assert runner.roles() == ["build", "review", "review"]
    assert _review_bodies(project) == []

    _drop_capture(tree)
    (tree / ".suite/FAIL_CAPTURE").write_text("1\n", encoding="utf-8")
    (tree / ".suite/FAIL_CAPTURE_WRITE").write_text("1\n", encoding="utf-8")
    runner.behave = _reviewer()

    assert verify(run) is None

    assert runner.roles() == ["build", "review", "review", "repair", "review"]
    bodies = _review_bodies(project)
    assert len(bodies) == 1
    assert "PASS" in bodies[0]


def test_a_blocking_capture_retry_with_unusable_output_enters_repair(tmp_path: Path) -> None:
    project, run, runner, _ = _built(
        tmp_path, _reviewer(PASS, omit="new-390.png"), _config(capture_gate="block")
    )
    tree = run.ready.place.worktree
    with pytest.raises(ValueError, match=r"visual must name every listed screen"):
        verify(run)

    _drop_capture(tree)
    (tree / ".suite/FAIL_CAPTURE").write_text("1\n", encoding="utf-8")
    runner.behave = _reviewer()

    assert verify(run) is None
    assert runner.roles() == ["build", "review", "review", "repair", "review"]
    assert len(_review_bodies(project)) == 1


def test_output_that_stays_stale_after_one_run_stops_before_the_review(tmp_path: Path) -> None:
    project, run, runner, calls = _built(tmp_path, _reviewer(), _config(mode="stale"))

    with pytest.raises(JobFailed, match=r"no usable capture at .* after one capture run.*stale"):
        verify(run)

    assert runner.roles() == ["build"]
    assert _review_bodies(project) == []
    assert len(_runs(calls)) == 1


def test_a_missing_before_image_states_the_reason(tmp_path: Path) -> None:
    _, run, runner, _ = _built(tmp_path, _reviewer(), _config(), fail_base=True)

    assert verify(run) is None

    prompt = runner.calls[-1].prompt
    assert _listed(prompt) == [
        "changed-1280.png",
        "changed-390.png",
        "equal-1280.png",
        "equal-390.png",
        "new-1280.png",
        "new-390.png",
    ]
    reason = "No before image exists for any screen. The reason: merge-base capture unavailable"
    assert reason in prompt
    assert "exited 3: capture unavailable" in prompt
    assert "  - before: none, see the reason above" in prompt
    assert not any((run.ready.place.worktree / ".suite/capture-base").iterdir())


def _plain_result(text: str) -> AgentResult:
    return AgentResult("ok", "none", text, "fake")


def _opened_result(text: str, opened_paths: list[str]) -> AgentResult:
    # Base AgentResult has no opened_paths field; the overlay still has to return one.
    if "opened_paths" in AgentResult.__dataclass_fields__:
        return AgentResult("ok", "none", text, "fake", opened_paths=opened_paths)

    @dataclass(frozen=True)
    class OpenedResult(AgentResult):
        opened_paths: list[str] = field(kw_only=True)

    return OpenedResult("ok", "none", text, "fake", opened_paths=opened_paths)


def _assert_unopened_listed_image_is_invalid(tmp_path: Path, omitted: str) -> None:
    reviewer = _reviewer()

    def behave(call: Call) -> AgentResult:
        text = reviewer(call)
        if call.role != "review":
            return _plain_result(text or "done")
        listed = listed_images(call.prompt)
        assert omitted in listed
        opened = [path for path in listed if path != omitted]
        return _opened_result(text or "", opened)

    project, run, _, _ = _built(tmp_path, behave, _config())

    with pytest.raises(ValueError, match=r"opened_paths must include every listed image"):
        verify(run)

    assert _review_bodies(project) == []


def test_a_visual_review_that_names_a_screen_without_opening_it_is_invalid(
    tmp_path: Path,
) -> None:
    for omitted in (".suite/capture-head/new-390.png", ".suite/capture-base/changed-390.png"):
        _assert_unopened_listed_image_is_invalid(tmp_path / omitted.replace("/", "_"), omitted)


def test_a_visual_review_that_opened_every_listed_screen_can_pass(tmp_path: Path) -> None:
    reviewer = _reviewer()

    def behave(call: Call) -> str | AgentResult | None:
        text = reviewer(call)
        if call.role != "review":
            return text
        opened = [
            str(call.cwd / path) if path.startswith(".suite/capture-base/") else path
            for path in listed_images(call.prompt)
        ]
        return AgentResult("ok", "none", text or "", "fake", opened_paths=opened)

    project, run, runner, _ = _built(tmp_path, behave, _config())

    assert verify(run) is None

    assert runner.roles() == ["build", "review"]
    (body,) = _review_bodies(project)
    visual = parse_recorded_review(body)["integration"].get("visual", "")
    assert all(screen in visual for screen in SCREENS)


def test_a_cached_visual_pass_without_image_open_evidence_is_reviewed_again(tmp_path: Path) -> None:
    _, run, runner, _ = _built(tmp_path, _reviewer(), _config())
    assert verify(run) is None
    marker = run.progress.directory / "visual-review.json"
    old_marker = json.loads(marker.read_text())
    del old_marker["opened_images"]
    marker.write_text(json.dumps(old_marker))

    assert verify(run) is None

    assert runner.roles() == ["build", "review", "review"]


def test_a_review_that_omits_a_listed_screen_is_invalid(tmp_path: Path) -> None:
    project, run, _, _ = _built(tmp_path, _reviewer(omit="new-390.png"), _config())

    with pytest.raises(ValueError, match=r"visual must name every listed screen; missing: new-390"):
        verify(run)

    assert _review_bodies(project) == []


def test_a_review_without_a_visual_line_is_invalid_when_screens_are_listed(
    tmp_path: Path,
) -> None:
    def behave(call: Call) -> str | None:
        if call.role == "review":
            return PASS
        write_tasks(call)
        return None

    project, run, _, _ = _built(tmp_path, behave, _config())

    with pytest.raises(ValueError, match="exactly one visual: field"):
        verify(run)

    assert _review_bodies(project) == []


def test_a_diff_outside_the_check_scope_gets_no_visual_section(tmp_path: Path) -> None:
    config = _config(scope="ui/**", tag="vision") + _agents(tagged=False)
    project, run, runner, calls = _built(tmp_path, _reviewer(), config)

    assert verify(run) is None

    prompt = runner.calls[-1].prompt
    assert "\n## Visual evidence" not in prompt
    assert not calls.exists()
    assert not (run.ready.place.worktree / ".suite/capture-base").exists()
    (body,) = _review_bodies(project)
    assert "visual" not in parse_recorded_review(body)["integration"]


def test_a_screen_that_only_the_base_changed_gets_no_visual_section(tmp_path: Path) -> None:
    config = _config(scope="ui/**", tag="vision") + _agents(tagged=False)
    project, run, runner, calls = _built(tmp_path, _reviewer(), config)
    (project.project_root / "ui").mkdir()
    (project.project_root / "ui/page.txt").write_text("base only\n", encoding="utf-8")
    git(project.project_root, "add", "ui/page.txt")
    git(project.project_root, "commit", "-qm", "base only")

    assert verify(run) is None

    prompt = runner.calls[-1].prompt
    assert "\n## Visual evidence" not in prompt
    assert "base only" not in prompt
    assert not calls.exists()


def test_a_diff_with_no_changed_screen_still_needs_a_visual_line(tmp_path: Path) -> None:
    config = _config(tag="vision") + _agents(tagged=True)
    equal = {"equal": "red", "changed": "blue"}
    project, run, runner, _ = _built(tmp_path, _reviewer(), config, head_screens=equal)

    assert verify(run) is None

    prompt = runner.calls[-1].prompt
    assert "No rendered screen differs from the merge base." in prompt
    assert _listed(prompt) == []
    assert len(_review_bodies(project)) == 1


def test_unchanged_screens_still_need_a_tagged_runner(tmp_path: Path) -> None:
    config = _config(tag="vision") + _agents(tagged=False)
    equal = {"equal": "red", "changed": "blue"}
    _, run, runner, _ = _built(tmp_path, _reviewer(), config, head_screens=equal)

    with pytest.raises(JobFailed, match="tag 'vision'"):
        verify(run)

    assert runner.roles() == ["build"]


def test_an_equal_capture_after_a_recorded_pass_keeps_the_pass(tmp_path: Path) -> None:
    _, run, runner, calls = _built(tmp_path, _reviewer(), _config())
    tree = run.ready.place.worktree
    assert verify(run) is None
    shutil.rmtree(tree / ".suite/capture")

    assert verify(run) is None

    head = git(tree, "rev-parse", "HEAD")
    assert _runs(calls).count(head) == 2
    assert json.loads((tree / ".suite/capture/manifest.json").read_text())["revision"] == head
    assert runner.roles() == ["build", "review"]


@pytest.mark.parametrize("name", ["equal-390.png", "changed-390.png"])
def test_a_recorded_pass_covers_only_the_images_it_reviewed(tmp_path: Path, name: str) -> None:
    _, run, runner, calls = _built(tmp_path, _reviewer(), _config())
    capture = run.ready.place.worktree / ".suite/capture"
    assert verify(run) is None
    assert verify(run) is None
    assert runner.roles() == ["build", "review"]
    with Image.new("RGB", (390, 1), "green") as image:
        image.save(capture / name)

    assert verify(run) is None

    assert runner.roles() == ["build", "review", "review"]
    assert name in _listed(runner.calls[-1].prompt)
    assert len(_runs(calls)) == 2


def test_a_capture_that_changes_during_a_review_does_not_change_its_images(
    tmp_path: Path,
) -> None:
    reviewer = _reviewer()
    seen: list[object] = []

    def behave(call: Call) -> str | None:
        if call.role == "review":
            with Image.new("RGB", (390, 1), "green") as image:
                image.save(call.cwd / ".suite/capture/changed-390.png")
            with Image.open(call.cwd / ".suite/capture-head/changed-390.png") as image:
                seen.append(image.convert("RGB").getpixel((0, 0)))
        return reviewer(call)

    _, run, runner, _ = _built(tmp_path, behave, _config())

    assert verify(run) is None
    assert seen == [(255, 0, 0)]

    assert verify(run) is None
    assert runner.roles() == ["build", "review", "review"]
    assert seen == [(255, 0, 0), (0, 128, 0)]


@pytest.mark.parametrize(("scope", "refused"), [("a.txt", True), ("ui/**", False)])
def test_a_manual_record_cannot_replace_a_visual_review(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], scope: str, refused: bool
) -> None:
    project, run, _, _ = _built(tmp_path, _reviewer(), _config(scope=scope))
    report = tmp_path / "review.txt"
    report.write_text(PASS, encoding="utf-8")

    code = cli.main(
        [
            "levels",
            "record",
            "--cwd",
            str(run.ready.place.worktree),
            "--store",
            str(project.project_root),
            "--check",
            "review",
            "--input",
            str(report),
            "--trigger",
            "phase-verify",
            "--phase",
            run.phase,
            "--effort",
            run.ready.phase.effort,
        ]
    )

    assert (code != 0) is refused
    assert len(_review_bodies(project)) == (0 if refused else 1)
    message = f"run `orchestra deliver start {run.phase}`"
    assert (message in capsys.readouterr().err) is refused


def test_only_a_passing_review_records_its_images(tmp_path: Path) -> None:
    reviewer = _reviewer(needs_work(), PASS)
    log: list[Path] = []
    after_needs_work: list[str | None] = []

    def behave(call: Call) -> str | None:
        if call.role == "repair":
            head = git(call.cwd, "rev-parse", "HEAD")
            after_needs_work.append(reviewed_images(log[0], head))
        return reviewer(call)

    _, run, _, _ = _built(tmp_path, behave, _config())
    log.append(run.progress.directory)

    assert verify(run) is None

    assert after_needs_work == [None]
    head = git(run.ready.place.worktree, "rev-parse", "HEAD")
    assert reviewed_images(log[0], head) is not None


@pytest.mark.parametrize("recapture", [False, True])
def test_a_ready_landing_needs_the_images_of_the_passing_review(
    tmp_path: Path, recapture: bool
) -> None:
    reviewer = _reviewer()

    def behave(call: Call) -> str | None:
        return OUTCOME if call.role == "outcome" else reviewer(call)

    config = _config() + '\n[land]\nadapter = "none"\n'
    project, run, _, _ = _built(tmp_path, behave, config)
    tree = run.ready.place.worktree
    workspace = Workspace.resolve(run.ready.place.repo)
    assert verify(run) is None
    if recapture:
        with Image.new("RGB", (390, 1), "green") as image:
            image.save(tree / ".suite/capture/changed-390.png")
        with pytest.raises(VisualEvidenceError, match="differ from the reviewed screens"):
            finish(run, workspace, github_client, None)
        return

    assert finish(run, workspace, github_client, None) == Delivered("", False)

    head = git(tree, "rev-parse", "HEAD")
    assert find_visual_report(project, run.phase, head) is not None


def test_the_repeat_review_brief_lists_the_screens_again(tmp_path: Path) -> None:
    _, run, runner, calls = _built(tmp_path, _reviewer(needs_work(), PASS), _config())

    assert verify(run) is None

    assert runner.roles() == ["build", "review", "repair", "review"]
    first, second = (call.prompt for call in runner.calls if call.role == "review")
    assert _listed(first) == _listed(second) == list(SCREENS)
    assert "## Prior review" in second
    assert "## Visual evidence" in second
    assert len(_runs(calls)) == 3


def test_a_tagged_runner_takes_the_review_of_listed_screens(tmp_path: Path) -> None:
    config = _config(tag="vision") + _agents(tagged=True)
    _, run, runner, _ = _built(tmp_path, _reviewer(), config)

    assert verify(run) is None

    build_call, review_call = runner.calls
    assert (build_call.role, build_call.model) == ("build", "base-model")
    assert (review_call.role, review_call.model) == ("review", "top-model")


def test_an_untagged_pool_stops_the_review_with_an_error_that_names_the_tag(
    tmp_path: Path,
) -> None:
    config = _config(tag="vision") + _agents(tagged=False)
    _, run, runner, _ = _built(tmp_path, _reviewer(), config)

    with pytest.raises(JobFailed, match="tag 'vision'"):
        verify(run)

    assert runner.roles() == ["build"]


@pytest.mark.parametrize(
    ("visual", "message"),
    [
        ("", "exactly one visual: field"),
        ("new-1280.png only", "missing: changed-1280.png"),
        ("xchanged-1280.png and new-1280.png", "missing: changed-1280.png"),
        ("changed-1280.png.bak and new-1280.png", "missing: changed-1280.png"),
    ],
)
def test_the_visual_line_must_name_each_listed_screen(visual: str, message: str) -> None:
    text = PASS + (f"  visual: {visual}\n" if visual else "")
    with pytest.raises(ValueError, match=message):
        validate_reviewer_output(text, screens=["changed-1280.png", "new-1280.png"])


def test_a_visual_review_without_listed_screens_needs_a_visual_line() -> None:
    with pytest.raises(ValueError, match="exactly one visual: field"):
        validate_reviewer_output(PASS, screens=())
    parsed = validate_reviewer_output(PASS + "  visual: no screen changed\n", screens=())
    assert parsed["integration"].get("visual") == "no screen changed"


def test_the_visual_line_passes_when_it_names_every_screen() -> None:
    text = PASS + "  visual: changed-1280.png, then new-1280.png.\n"
    parsed = validate_reviewer_output(text, screens=["changed-1280.png", "new-1280.png"])
    assert parsed["integration"].get("visual") == "changed-1280.png, then new-1280.png."


def test_an_opened_path_through_a_symlink_to_another_file_is_invalid(tmp_path: Path) -> None:
    reviewer = _reviewer()
    elsewhere = tmp_path / "elsewhere" / "inner"
    elsewhere.mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(elsewhere)

    def behave(call: Call) -> str | AgentResult | None:
        text = reviewer(call)
        if call.role != "review":
            return text
        inside = call.cwd.relative_to(tmp_path)
        opened = [f"{link}/../{inside}/{path}" for path in listed_images(call.prompt)]
        return AgentResult("ok", "none", text or "", "fake", opened_paths=opened)

    project, run, _, _ = _built(tmp_path, behave, _config())

    with pytest.raises(ValueError, match="opened_paths must include every listed image"):
        verify(run)

    assert _review_bodies(project) == []


def test_an_opened_path_through_an_alias_of_the_worktree_can_pass(tmp_path: Path) -> None:
    reviewer = _reviewer()
    alias = tmp_path / "alias"

    def behave(call: Call) -> str | AgentResult | None:
        text = reviewer(call)
        if call.role != "review":
            return text
        if not alias.is_symlink():
            alias.symlink_to(call.cwd)
        opened = [str(alias / path) for path in listed_images(call.prompt)]
        return AgentResult("ok", "none", text or "", "fake", opened_paths=opened)

    project, run, _, _ = _built(tmp_path, behave, _config())

    assert verify(run) is None
    assert len(_review_bodies(project)) == 1


@pytest.mark.parametrize("claim", ["I did not open ui-390.png", "ui-390.png was not opened"])
def test_a_visual_line_that_says_an_image_was_not_opened_is_invalid(claim: str) -> None:
    text = PASS + f"  visual: {claim}\n"
    with pytest.raises(ValueError, match="not opened"):
        validate_reviewer_output(text, screens=["ui-390.png"])


def test_a_visual_line_is_optional_without_listed_screens() -> None:
    assert "visual" not in validate_reviewer_output(PASS)["integration"]

from __future__ import annotations

import subprocess
from pathlib import Path

from orchestra.conductor.verification.levels import TriggerRun, run_trigger

BASE = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

"""


class _Done:
    returncode = 0


class _Recorder:
    def __init__(self) -> None:
        self.commands: list[str] = []

    def __call__(self, command: str, **_kwargs: object) -> _Done:
        self.commands.append(command)
        return _Done()


def _scoped(check_id: str, command: str, scope: list[str] | None = None) -> str:
    lines = [f"[checks.{check_id}]", 'kind = "static"', f"command = '{command}'"]
    if scope is not None:
        listed = ", ".join(f'"{s}"' for s in scope)
        lines.append(f"scope = [{listed}]")
    return "\n".join(lines) + "\n\n"


def _levels(trigger: str, checks: list[str]) -> str:
    listed = ", ".join(f'"{c}"' for c in checks)
    return f'[levels.lvl]\ntrigger = "{trigger}"\nbudget = 60\nchecks = [{listed}]\n\n'


def _write(root: Path, body: str) -> None:
    (root / "orchestra.toml").write_text(BASE + body, encoding="utf-8")


def _outcome(run: TriggerRun, check_id: str):
    matches = [o for o in run.outcomes if o.check_id == check_id]
    assert len(matches) == 1
    return matches[0]


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _repo(root: Path, changed: list[str]) -> None:
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / "seed.txt").write_text("seed", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "seed")
    _git(root, "checkout", "-b", "feature")
    for name in changed:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("change", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "change")


def test_skip_when_no_changed_path_in_scope_names_scope(tmp_path: Path) -> None:
    _write(tmp_path, _scoped("web", "lint {files}", ["web/**"]) + _levels("task-close", ["web"]))
    recorder = _Recorder()
    run = run_trigger(
        tmp_path,
        "task-close",
        "rev1",
        runner=recorder,
        base="main",
        changed_paths=["orchestra/a.py"],
    )
    outcome = _outcome(run, "web")
    assert outcome.status == "skip"
    assert "web/**" in outcome.reason
    assert recorder.commands == []


def test_skip_is_not_a_pass_and_does_not_block(tmp_path: Path) -> None:
    _write(tmp_path, _scoped("web", "lint {files}", ["web/**"]) + _levels("phase-verify", ["web"]))
    run = run_trigger(
        tmp_path,
        "phase-verify",
        "rev1",
        runner=_Recorder(),
        base="main",
        changed_paths=["orchestra/a.py"],
    )
    outcome = _outcome(run, "web")
    assert outcome.status == "skip"
    assert outcome.status != "pass"
    assert not run.blocked


def test_skip_when_changed_paths_empty_for_scoped_check(tmp_path: Path) -> None:
    _write(tmp_path, _scoped("web", "lint", ["web/**"]) + _levels("task-close", ["web"]))
    run = run_trigger(
        tmp_path, "task-close", "rev1", runner=_Recorder(), base="main", changed_paths=[]
    )
    assert _outcome(run, "web").status == "skip"


def test_task_close_changed_paths_expand_only_in_scope_files(tmp_path: Path) -> None:
    _write(tmp_path, _scoped("web", "lint {files}", ["web/**"]) + _levels("task-close", ["web"]))
    recorder = _Recorder()
    run = run_trigger(
        tmp_path,
        "task-close",
        "rev1",
        runner=recorder,
        base="main",
        changed_paths=["web/a.ts", "orchestra/b.py", "web/c.ts"],
    )
    assert _outcome(run, "web").status == "pass"
    assert recorder.commands == ["lint web/a.ts web/c.ts"]


def test_phase_verify_changed_paths_command_without_files_runs_in_full(tmp_path: Path) -> None:
    _write(tmp_path, _scoped("web", "make web", ["web/**"]) + _levels("phase-verify", ["web"]))
    recorder = _Recorder()
    run = run_trigger(
        tmp_path, "phase-verify", "rev1", runner=recorder, base="main", changed_paths=["web/a.ts"]
    )
    assert _outcome(run, "web").status == "pass"
    assert recorder.commands == ["make web"]


def test_task_close_changed_paths_unscoped_check_runs_in_full(tmp_path: Path) -> None:
    _write(tmp_path, _scoped("all", "lint {files}") + _levels("task-close", ["all"]))
    recorder = _Recorder()
    run = run_trigger(
        tmp_path,
        "task-close",
        "rev1",
        runner=recorder,
        base="main",
        changed_paths=["orchestra/b.py"],
    )
    assert _outcome(run, "all").status == "pass"
    assert len(recorder.commands) == 1
    assert "orchestra/b.py" not in recorder.commands[0]


def test_task_close_uses_base_diff_paths(tmp_path: Path) -> None:
    _repo(tmp_path, ["web/a.ts", "docs/readme.md"])
    _write(tmp_path, _scoped("web", "lint {files}", ["web/**"]) + _levels("task-close", ["web"]))
    recorder = _Recorder()
    run = run_trigger(tmp_path, "task-close", "rev1", runner=recorder, base="main")
    assert _outcome(run, "web").status == "pass"
    assert recorder.commands == ["lint web/a.ts"]


def test_phase_verify_base_diff_without_scope_match_skips(tmp_path: Path) -> None:
    _repo(tmp_path, ["docs/readme.md"])
    _write(tmp_path, _scoped("web", "lint {files}", ["web/**"]) + _levels("phase-verify", ["web"]))
    recorder = _Recorder()
    run = run_trigger(tmp_path, "phase-verify", "rev1", runner=recorder, base="main")
    assert _outcome(run, "web").status == "skip"
    assert recorder.commands == []


def test_task_close_git_failure_fails_check_not_skip(tmp_path: Path) -> None:
    _write(tmp_path, _scoped("web", "lint {files}", ["web/**"]) + _levels("task-close", ["web"]))
    recorder = _Recorder()
    run = run_trigger(tmp_path, "task-close", "rev1", runner=recorder, base="main")
    assert _outcome(run, "web").status == "fail"
    assert run.blocked
    assert recorder.commands == []


def test_land_runs_full_scoped_check_without_in_scope_change(tmp_path: Path) -> None:
    _repo(tmp_path, ["docs/readme.md"])
    _write(tmp_path, _scoped("web", "lint {files}", ["web/**"]) + _levels("land", ["web"]))
    recorder = _Recorder()
    run = run_trigger(tmp_path, "land", "rev1", runner=recorder, base=None)
    outcome = _outcome(run, "web")
    assert outcome.status == "pass"
    assert len(recorder.commands) == 1
    assert recorder.commands[0].startswith("lint")


def test_phase_verify_runs_when_the_diff_only_deletes_a_scoped_file(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    plugin = tmp_path / ".cursor-plugin"
    plugin.mkdir()
    (plugin / "marketplace.json").write_text("{}\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "seed")
    _git(tmp_path, "checkout", "-b", "feature")
    _git(tmp_path, "rm", ".cursor-plugin/marketplace.json")
    _git(tmp_path, "commit", "-m", "delete")
    _write(
        tmp_path,
        _scoped("plugin-names", "check-plugin", [".cursor-plugin/**"])
        + _levels("phase-verify", ["plugin-names"]),
    )
    recorder = _Recorder()
    run = run_trigger(tmp_path, "phase-verify", "rev1", runner=recorder, base="main")
    assert _outcome(run, "plugin-names").status == "pass"
    assert recorder.commands == ["check-plugin"]


def test_land_runs_full_ignores_passed_changed_paths(tmp_path: Path) -> None:
    _write(tmp_path, _scoped("web", "make web", ["web/**"]) + _levels("land", ["web"]))
    recorder = _Recorder()
    run = run_trigger(
        tmp_path, "land", "rev1", runner=recorder, base=None, changed_paths=["orchestra/a.py"]
    )
    assert _outcome(run, "web").status == "pass"
    assert recorder.commands == ["make web"]

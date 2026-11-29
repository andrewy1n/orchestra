"""The CLI exposes the reviewer, suite, landing, and store surfaces.

A skill must be able to run the phase-end reviewer, the configured suite, and
store-bound ``canon`` calls with ``orchestra`` alone. These tests
pin the subcommands the skills name and smoke-call each one without touching a
real store or tmux server.
"""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import REPO_ROOT, git, make_git_repo

sys.path.insert(0, str(REPO_ROOT))

from orchestra import cli
from orchestra.canon.errors import StoreError
from orchestra.canon.project import open_store
from orchestra.canon.workspace import Workspace
from orchestra.conductor.verification.suite import suite

# Every runtime call a skill makes must be one of these named commands.
HELP_PATHS = [
    ["idea"],
    ["analyze"],
    ["gate"],
    ["land"],
    ["review-brief"],
    ["suite", "policy"],
    ["suite", "start"],
    ["suite", "poll"],
    ["suite", "collect"],
    ["suite", "record"],
    ["store", "path"],
    ["store", "run"],
    ["store", "ensure"],
]


def run(argv: list[str], capsys) -> tuple[int, str, str]:
    code = cli.main(argv)
    out, err = capsys.readouterr()
    return code, out, err


def completed(args: tuple[str, ...], stdout: str = "", returncode: int = 0):
    return subprocess.CompletedProcess(list(args), returncode, stdout, "")


def make_design(path: Path, suite_policy: dict | None = None) -> Path:
    config = path / ".canon" / "config.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    settings: dict = {}
    if suite_policy is not None:
        settings["conductor"] = {"phase_gate": {"suite": suite_policy}}
    config.write_text(json.dumps({"format": "canon/1", "schemas": {}, "settings": settings}))
    suite_text = ""
    if suite_policy is not None:
        suite_text = (
            "\n[suite]\n"
            f"mode = {json.dumps(suite_policy.get('mode', 'none'))}\n"
            f"command = {json.dumps(suite_policy.get('command', ''))}\n"
            f"gate = {json.dumps(suite_policy.get('gate', 'required'))}\n"
        )
    (path / "orchestra.toml").write_text(
        '[verify.stages]\nphase = ["unit"]\n\n'
        '[verify.unit]\nrunner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]\n'
        f"{suite_text}",
        encoding="utf-8",
    )
    return config


@pytest.mark.parametrize("argv", HELP_PATHS, ids=lambda argv: "-".join(argv))
def test_each_runtime_command_has_help(argv):
    with pytest.raises(SystemExit) as exit_info:
        cli.main([*argv, "--help"])
    assert exit_info.value.code == 0


def test_top_level_help_names_the_runtime_surface(capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--help"])
    assert exit_info.value.code == 0
    text = capsys.readouterr().out
    for name in ("analyze", "review-brief", "land", "suite", "store"):
        assert name in text


def _repo_with_phase_commit(root: Path) -> str:
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "test")
    git(root, "commit", "--allow-empty", "-qm", "base")
    git(root, "switch", "-qc", "phase")
    (root / "reviewed.txt").write_text("reviewed line\n")
    git(root, "add", "reviewed.txt")
    git(root, "commit", "-qm", "phase")
    return git(root, "rev-parse", "HEAD").stdout.strip()


def test_review_brief_smoke(tmp_path, monkeypatch, capsys):
    head = _repo_with_phase_commit(tmp_path)
    records = [
        {
            "record_type": "score:work-item",
            "subject": "tabs",
            "title": "Implement tabs",
            "body": "Implement the status tabs.",
        },
        {
            "record_type": "score:acceptance",
            "subject": "tabs",
            "criterion": "Tabs render both filters.",
        },
        {
            "record_type": "score:specification",
            "subject": "tabs-spec",
            "title": "Tabs specification",
            "body": "## Requirements\n\nR6: Name commands, not modules.",
        },
        {
            "record_type": "conductor:execution-report",
            "subject": "tabs",
            "body": "SECRET_BUILDER_NOTES",
        },
    ]
    calls: list[str] = []

    class _Project:
        project_root = tmp_path

        def list(self, record_type: str):
            calls.append(record_type)
            return [row for row in records if row.get("record_type") == record_type]

    class _Location:
        def open(self):
            return _Project()

    monkeypatch.setattr(Workspace, "resolve", lambda *_args, **_kwargs: _Location())

    code, out, err = run(
        [
            "review-brief",
            "--cwd",
            str(tmp_path),
            "--base",
            "main",
            "--phase-head",
            head,
        ],
        capsys,
    )
    assert code == 0, err
    assert "Implement the status tabs." in out
    assert "Tabs render both filters." in out
    assert "Name commands, not modules." in out
    assert "+reviewed line" in out
    assert f"main..{head}" in out
    assert "SECRET_BUILDER_NOTES" not in out
    assert calls


def test_review_brief_reads_only_stored_record_kinds(tmp_path, monkeypatch, capsys):
    head = _repo_with_phase_commit(tmp_path)
    calls: list[str] = []

    class _Project:
        def list(self, record_type: str):
            calls.append(record_type)
            return []

    class _Location:
        def open(self):
            return _Project()

    monkeypatch.setattr(Workspace, "resolve", lambda *_args, **_kwargs: _Location())
    code, out, err = run(
        [
            "review-brief",
            "--cwd",
            str(tmp_path),
            "--base",
            "main",
            "--phase-head",
            head,
        ],
        capsys,
    )
    assert code == 0, err
    assert out.startswith("# Reviewer brief")
    assert "score:requirement" not in calls


def test_review_brief_refuses_partial_records_on_read_failure(tmp_path, monkeypatch, capsys):
    destination = tmp_path / "brief.md"

    class _Project:
        def list(self, record_type: str):
            if record_type == "score:acceptance":
                raise StoreError("unavailable")
            if record_type == "score:work-item":
                return [{"record_type": record_type, "subject": "task"}]
            return []

    class _Location:
        def open(self):
            return _Project()

    monkeypatch.setattr(Workspace, "resolve", lambda *_args, **_kwargs: _Location())

    code, out, err = run(
        [
            "review-brief",
            "--cwd",
            str(tmp_path),
            "--base",
            "main",
            "--phase-head",
            "abc1234",
            "--out",
            str(destination),
        ],
        capsys,
    )

    assert code == 2
    assert out == ""
    assert "score:acceptance" in err
    assert not destination.exists()


def test_suite_policy_smoke(tmp_path, capsys):
    make_design(
        tmp_path,
        {"mode": "smoke", "command": "pytest -q", "gate": "required"},
    )
    code, out, err = run(["suite", "policy", "--cwd", str(tmp_path)], capsys)
    assert code == 0, err
    policy = json.loads(out)
    assert policy["mode"] == "smoke"
    assert policy["gate"] == "required"
    assert policy["run_locally"] is True
    assert policy["blocks_merge"] is True


def test_suite_start_smoke(tmp_path, monkeypatch, capsys):
    work = tmp_path / "worktree"
    work.mkdir()
    make_design(work)
    started = suite.SuiteStart(
        session_name="orchestra-suite-p1",
        worktree=work,
        phase_slug="p1",
        phase_head="abc1234",
        log_path=work / ".suite" / "orchestra-suite-p1.log",
        exit_path=work / ".suite" / "orchestra-suite-p1.exit",
        started_monotonic=time.monotonic(),
    )
    monkeypatch.setattr(
        "orchestra.conductor.verification.suite.suite.start_suite_background",
        lambda **kwargs: started,
    )
    code, out, err = run(["suite", "start", "--cwd", str(work), "--phase", "p1"], capsys)
    assert code == 0, err
    handle = json.loads(out)
    assert handle["state"] == "started"
    assert handle["session_name"] == "orchestra-suite-p1"
    assert handle["exit_path"].endswith("orchestra-suite-p1.exit")


def _git_worktree() -> Path:
    repo = make_git_repo()
    (repo / ".gitignore").write_text(".suite/\n")
    make_design(repo, {"mode": "full", "command": "true", "gate": "required"})
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "suite config")
    return repo


def test_suite_poll_running_then_finished(capsys):
    repo = _git_worktree()
    marker = repo / ".suite" / "release"
    command = (
        f"while [ ! -f {shlex.quote(str(marker))} ]; do sleep 0.02; done; printf '1 passed\\n'"
    )
    code, out, err = run(
        [
            "suite",
            "start",
            "--cwd",
            str(repo),
            "--phase",
            "p1",
            "--command",
            command,
            "--allow-dirty",
        ],
        capsys,
    )
    assert code == 0, err
    run_id = json.loads(out)["run_id"]
    poll_args = ["suite", "poll", "--cwd", str(repo), "--phase", "p1", "--run-id", run_id]
    code, out, err = run([*poll_args, "--allow-dirty"], capsys)
    assert code == 3
    assert json.loads(out)["state"] == "running"

    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    marker.touch()
    deadline = time.monotonic() + 5
    code, out, err = run([*poll_args, "--allow-dirty"], capsys)
    while code == 3 and time.monotonic() < deadline:
        time.sleep(0.02)
        code, out, err = run([*poll_args, "--allow-dirty"], capsys)
    assert code == 0, err
    result = json.loads(out)
    assert result["result"] == "pass"
    assert result["revision"] == head
    assert result["exit_code"] == 0


def test_suite_collect_reports_failures(capsys):
    repo = _git_worktree()
    command = "printf 'FAILED tests/test_foo.py::test_bar - AssertionError\\n'; exit 1"
    code, out, err = run(
        [
            "suite",
            "start",
            "--cwd",
            str(repo),
            "--phase",
            "p1",
            "--command",
            command,
            "--allow-dirty",
        ],
        capsys,
    )
    assert code == 0, err
    run_id = json.loads(out)["run_id"]
    poll_args = ["suite", "poll", "--cwd", str(repo), "--phase", "p1", "--run-id", run_id]
    deadline = time.monotonic() + 5
    code, out, err = run([*poll_args, "--allow-dirty"], capsys)
    while code == 3 and time.monotonic() < deadline:
        time.sleep(0.02)
        code, out, err = run([*poll_args, "--allow-dirty"], capsys)
    collect_args = [
        "suite",
        "collect",
        "--cwd",
        str(repo),
        "--phase",
        "p1",
        "--run-id",
        run_id,
        "--allow-dirty",
    ]
    code, out, err = run(collect_args, capsys)
    assert code == 1, err
    result = json.loads(out)
    assert result["result"] == "fail"
    assert result["failing_node_ids"] == ["tests/test_foo.py::test_bar"]


def test_suite_legacy_artifacts_are_diagnostic_only(
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _git_worktree()
    suite_dir = repo / ".suite"
    suite_dir.mkdir()
    (suite_dir / "orchestra-suite-p1.log").write_text("1 passed\n")
    (suite_dir / "orchestra-suite-p1.exit").write_text("0\n")

    code, out, err = run(
        ["suite", "poll", "--cwd", str(repo), "--phase", "p1"],
        capsys,
    )

    assert code == 2
    assert not out
    assert "legacy suite artifacts cannot prove a run" in err


def test_suite_record_smoke(tmp_path, monkeypatch, capsys):
    repo = _git_worktree()
    code, out, err = run(
        [
            "suite",
            "start",
            "--cwd",
            str(repo),
            "--phase",
            "p1",
            "--command",
            "printf '1 passed\\n'",
            "--allow-dirty",
        ],
        capsys,
    )
    assert code == 0, err
    run_id = json.loads(out)["run_id"]
    (tmp_path / ".canon").mkdir()
    (tmp_path / ".canon" / "config.json").write_text(
        '{"format":"canon/1","schemas":{},"settings":{}}'
    )
    poll_args = ["suite", "poll", "--cwd", str(repo), "--phase", "p1", "--run-id", run_id]
    deadline = time.monotonic() + 5
    code, out, err = run([*poll_args, "--allow-dirty"], capsys)
    while code == 3 and time.monotonic() < deadline:
        time.sleep(0.02)
        code, out, err = run([*poll_args, "--allow-dirty"], capsys)
    assert code == 0, err
    recorded: list[dict] = []

    class _Project:
        project_root = repo

        def create(self, **kwargs):
            recorded.append({"root": str(repo), **kwargs})
            return {"id": "rec-suite", "subject": kwargs.get("subject")}

    monkeypatch.setattr(Workspace, "open", lambda self: _Project())
    code, out, err = run(
        [
            "suite",
            "record",
            "--cwd",
            str(repo),
            "--phase",
            "p1",
            "--run-id",
            run_id,
            "--effort",
            "packaging",
            "--store",
            str(tmp_path),
            "--allow-dirty",
        ],
        capsys,
    )
    assert code == 0, err
    assert json.loads(out)["record"]["id"] == "rec-suite"
    assert len(recorded) == 1
    created = recorded[0]
    assert created["record_type"] == "tuner:check-run"
    assert created["subject"] == "p1-suite"
    assert created["payload"]["result"] == "pass"
    assert created["payload"]["effort"] == "packaging"
    assert created["payload"]["evidence_kind"] == "integration"
    assert "1 passed" in created["body"]


def _store_repo(tmp_path: Path) -> Path:
    repo = make_git_repo()
    assert make_design(repo).is_file()
    git(repo, "add", ".canon")
    git(repo, "commit", "-qm", "store")
    open_store(repo)
    return repo


def test_store_path_smoke(tmp_path, capsys):
    repo = _store_repo(tmp_path)
    code, out, err = run(["store", "path", "--cwd", str(repo), "--json"], capsys)
    assert code == 0, err
    target = json.loads(out)
    project = open_store(repo)
    assert target["store"] == str(project.store_path)
    assert target["binding"] == project.binding.location

    code, out, err = run(["store", "path", "--cwd", str(repo)], capsys)
    assert code == 0
    assert out.strip() == str(repo / ".canon")


def test_store_run_smoke(capsys):
    repo = make_git_repo()
    code, _, err = run(["store", "ensure", "--cwd", str(repo)], capsys)
    assert code == 0, err
    code, out, err = run(
        ["store", "run", "--cwd", str(repo), "--", "list", "--type", "score:work-item"],
        capsys,
    )
    assert code == 0, err
    assert json.loads(out) == {"records": [], "count": 0}


def test_store_ensure_creates_a_canon_store_once(tmp_path, capsys):
    fresh = make_git_repo()
    code, out, err = run(["store", "ensure", "--cwd", str(fresh), "--json"], capsys)
    assert code == 0, err
    ensured = json.loads(out)
    config = Path(ensured["store"]) / "config.json"
    assert ensured["store_ready"] is True
    assert set(json.loads(config.read_text())["schemas"]) == {"score", "conductor", "tuner"}

    config.write_text(json.dumps({"format": "canon/1", "schemas": {}, "settings": {"kept": True}}))
    code, out, err = run(["store", "ensure", "--cwd", str(fresh)], capsys)
    assert code == 0, err
    assert json.loads(config.read_text())["settings"] == {"kept": True}

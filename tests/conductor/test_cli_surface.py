"""The CLI exposes the reviewer, levels, landing, and store surfaces.

A skill must be able to run the phase-end reviewer, the configured levels, and
store-bound ``canon`` calls with ``orchestra`` alone. These tests
pin the subcommands the skills name and smoke-call each one without touching a
real store or tmux server.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import REPO_ROOT, git, make_git_repo

sys.path.insert(0, str(REPO_ROOT))

from orchestra import cli
from orchestra.canon.errors import StoreError
from orchestra.canon.project import open_store
from orchestra.canon.workspace import Workspace

# Every runtime call a skill makes must be one of these named commands.
HELP_PATHS = [
    ["idea"],
    ["gate"],
    ["land"],
    ["review-brief"],
    ["levels", "run"],
    ["levels", "start"],
    ["levels", "poll"],
    ["levels", "collect"],
    ["levels", "record"],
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


def make_design(path: Path) -> Path:
    config = path / ".canon" / "config.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({"format": "canon/1", "schemas": {}, "settings": {}}))
    (path / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]\n',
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
    for name in ("gate", "review-brief", "land", "levels", "store"):
        assert name in text


def _repo_with_phase_commit(root: Path) -> str:
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "test")
    (root / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]\n',
        encoding="utf-8",
    )
    git(root, "add", "orchestra.toml")
    git(root, "commit", "-qm", "base")
    git(root, "switch", "-qc", "phase")
    (root / "reviewed.txt").write_text("reviewed line\n")
    git(root, "add", "reviewed.txt")
    git(root, "commit", "-qm", "phase")
    return git(root, "rev-parse", "HEAD").stdout.strip()


def test_review_brief_smoke(tmp_path, monkeypatch, capsys):
    head = _repo_with_phase_commit(tmp_path)
    records = [
        {
            "id": "rec-tabs",
            "record_type": "score:work-item",
            "subject": "tabs",
            "lifecycle_state": "planned",
            "payload": {"title": "Implement tabs", "assignee": "", "effort": "e", "phase": ""},
            "title": "Implement tabs",
            "body": "Implement the status tabs.",
        },
        {
            "id": "rec-tabs-acceptance",
            "record_type": "score:acceptance",
            "subject": "tabs",
            "lifecycle_state": "active",
            "payload": {"method": "check", "effort": "e", "verify_command": "true", "phase": ""},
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

        def probe_records(self) -> None:
            return None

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
    fork = git(tmp_path, "rev-parse", "main").stdout.strip()
    assert f"git diff {fork}..{head}" in out
    assert "SECRET_BUILDER_NOTES" not in out
    assert calls


def test_review_brief_reads_only_stored_record_kinds(tmp_path, monkeypatch, capsys):
    head = _repo_with_phase_commit(tmp_path)
    calls: list[str] = []

    class _Project:
        def probe_records(self) -> None:
            return None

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
        def probe_records(self) -> None:
            return None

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

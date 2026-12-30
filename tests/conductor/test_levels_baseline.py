from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_levels_cli import _run
from test_sarif_checks import CHECK, GONE, Project, _report

from orchestra.conductor.landing.ci_parity import workflow_problems
from orchestra.config.project_config import load_project_config
from orchestra.tools import Git
from orchestra.tuner.evidence.sarif import baseline_path, load_baseline


@pytest.fixture()
def project(tmp_path: Path) -> Project:
    made = Project(tmp_path)
    made.report.write_text(_report(1, 2), encoding="utf-8")
    made.configure(made.emit(1))
    (made.root / ".gitignore").write_text(".suite/\n", encoding="utf-8")
    (made.root / "a.py").write_text("one\n", encoding="utf-8")
    _commit(made.root)
    return made


def _commit(root: Path) -> None:
    git = Git(root)
    git.run("add", "-A")
    done = git.run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c")
    assert done.returncode == 0, done.stderr


def _single(project: Project, capsys, check: str = CHECK) -> tuple[int, dict, str]:
    return _run(["levels", "run", "--cwd", str(project.root), "--check", check], capsys)


def _baseline(project: Project, capsys, check: str = CHECK) -> tuple[int, dict, str]:
    return _run(["levels", "baseline", check, "--cwd", str(project.root)], capsys)


def test_baseline_rewrites_from_the_latest_run(project: Project, capsys) -> None:
    assert _single(project, capsys)[0] == 1
    code, doc, err = _baseline(project, capsys)
    assert code == 0, err
    assert doc["findings"] == 2
    assert len(load_baseline(project.root, CHECK).fingerprints) == 2
    assert _single(project, capsys)[0] == 0


def test_baseline_rewrite_drops_stale_entries_and_can_repeat(project: Project, capsys) -> None:
    project.hold(_report(1), GONE)
    _commit(project.root)
    _single(project, capsys)
    assert _baseline(project, capsys)[0] == 0
    first = baseline_path(project.root, CHECK).read_bytes()
    assert _baseline(project, capsys)[0] == 0
    assert baseline_path(project.root, CHECK).read_bytes() == first
    assert not set(GONE) & set(load_baseline(project.root, CHECK).fingerprints)


def _refused(project: Project, capsys, text: str, check: str = CHECK) -> None:
    code, _doc, err = _baseline(project, capsys, check)
    assert code != 0
    assert text in err
    assert not baseline_path(project.root, CHECK).exists()


def test_baseline_refuses_an_unknown_check(project: Project, capsys) -> None:
    _refused(project, capsys, "unknown check", "nope")


def test_baseline_refuses_a_check_without_sarif(project: Project, capsys) -> None:
    with (project.root / "orchestra.toml").open("a", encoding="utf-8") as config:
        config.write('\n[checks.plain]\nkind = "static"\ncommand = "true"\n')
    _refused(project, capsys, "not a sarif check", "plain")


def test_baseline_refuses_without_a_latest_run(project: Project, capsys) -> None:
    _refused(project, capsys, "no latest SARIF")


def test_baseline_refuses_a_malformed_latest_report(project: Project, capsys) -> None:
    _single(project, capsys)
    project.kept.write_text("{", encoding="utf-8")
    _refused(project, capsys, "JSON")


def test_baseline_refuses_a_report_from_another_revision(project: Project, capsys) -> None:
    _single(project, capsys)
    (project.root / "a.py").write_text("two\n", encoding="utf-8")
    _commit(project.root)
    _refused(project, capsys, "tree changed")


@pytest.mark.parametrize("name", ["a.py", "added.py"])
def test_baseline_refuses_a_report_from_another_tree_state(
    project: Project, capsys, name: str
) -> None:
    _single(project, capsys)
    (project.root / name).write_text("edited\n", encoding="utf-8")
    _refused(project, capsys, "tree changed")


def test_baseline_refuses_a_report_without_its_state(project: Project, capsys) -> None:
    _single(project, capsys)
    project.kept.with_suffix(".state").unlink()
    _refused(project, capsys, "tree changed")


@pytest.mark.parametrize(
    ("command", "gate", "expected"),
    [("true", "block", 0), ("false", "block", 1), ("false", "advise", 1), ("sleep 5", "block", 1)],
)
def test_single_check_run_exits_by_status_whatever_the_gate(
    project: Project, capsys, command: str, gate: str, expected: int
) -> None:
    with (project.root / "orchestra.toml").open("a", encoding="utf-8") as config:
        config.write(
            f'\n[checks.plain]\nkind = "static"\ncommand = "{command}"\n'
            f'gate = "{gate}"\ntimeout = 1\nscope = ["nothing/**"]\n'
        )
    code, doc, _err = _single(project, capsys, "plain")
    assert code == expected
    assert [result["check_id"] for result in doc["results"]] == ["plain"]


def test_single_check_run_refuses_an_unknown_check(project: Project, capsys) -> None:
    code, _doc, err = _single(project, capsys, "nope")
    assert code != 0
    assert "unknown check" in err


def test_single_check_run_excludes_a_trigger(project: Project, capsys) -> None:
    argv = ["levels", "run", "--cwd", str(project.root), "--check", CHECK, "--trigger", "land"]
    with pytest.raises(SystemExit) as stopped:
        _run(argv, capsys)
    assert stopped.value.code == 2
    assert "not allowed with" in capsys.readouterr().err


def _workflow(line: str) -> str:
    return json.dumps({"jobs": {"j": {"steps": [{"run": line}]}}})


@pytest.mark.parametrize(
    ("line", "covered"),
    [
        (f"uv run orchestra levels run --check {CHECK}", True),
        (f"uv run orchestra levels run --check {CHECK} || true", False),
        (f"orchestra levels run --check {CHECK}", False),
        ("uv run orchestra levels run --check other", False),
    ],
)
def test_single_check_ci_line_covers_only_its_land_check(
    project: Project, line: str, covered: bool
) -> None:
    problems = workflow_problems(_workflow(line), load_project_config(project.root))
    assert (problems == []) is covered


def test_single_check_ci_line_is_the_only_way_to_cover_a_sarif_check(project: Project) -> None:
    config = load_project_config(project.root)
    command = config.checks[CHECK].command
    assert command is not None
    assert workflow_problems(_workflow(command), config)

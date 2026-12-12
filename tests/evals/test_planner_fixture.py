from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from evals.planner.fixture import _checkout, call_fixture
from orchestra.canon.backend import Backend, open_backend
from orchestra.canon.errors import StoreError
from orchestra.canon.modules import discover
from orchestra.canon.sync import init_store
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.validation import ValidationError
from orchestra.tools.cli_tool import Attempt, CliTool
from orchestra.tools.git import Git
from orchestra.tools.testing import ScriptedRun

REPO_ROOT = Path(__file__).resolve().parents[2]
PLAN_TIME = "2024-01-01T00:00:00+00:00"
EARLY = "2020-06-01T00:00:00+00:00"
LATE = "2023-12-31T23:30:00-02:00"
PHASE_BODY = "## Problem\nNeed a plan.\n## Approach\nWrite it.\n## Exit criteria\nIt exists.\n"
WORK_BODY = "## Description\nDo the work.\n"


class Model(CliTool):
    executable = "model"


class Canon(CliTool):
    executable = "canon"


def git(repo: Path, *args: str) -> str:
    return Git(repo, env=_clean_git_env()).text(*args).strip()


def _clean_git_env() -> dict[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if key not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}
    }


def canon(tree: Path, env: dict[str, str], *args: str) -> Attempt:
    return Canon(tree, timeout=None, env=env).attempt(args, None)


def real_record_count(backend: Backend) -> int:
    return sum(1 for _ in backend.iter_records())


def effort(subject: str, recorded_at: str, goal: str = "Ship") -> JsonObject:
    payload: JsonObject = {"goal": goal}
    return {
        "record_type": "score:effort",
        "subject": subject,
        "payload": payload,
        "recorded_at": recorded_at,
    }


def phase(subject: str, recorded_at: str, state: str) -> JsonObject:
    payload: JsonObject = {"title": "Planner eval", "ordinal": 1, "effort": "workflow"}
    return {
        "record_type": "score:phase",
        "subject": subject,
        "payload": payload,
        "body": PHASE_BODY,
        "lifecycle_state": state,
        "recorded_at": recorded_at,
    }


def work_item(subject: str, depends_on: list[str] | None = None) -> JsonObject:
    payload: JsonObject = {
        "title": subject,
        "assignee": "agent",
        "effort": "workflow",
        "phase": "planner-eval",
    }
    if depends_on is not None:
        depends: list[JsonValue] = list(depends_on)
        payload["depends_on"] = depends
    return {
        "record_type": "score:work-item",
        "subject": subject,
        "payload": payload,
        "body": WORK_BODY,
        "recorded_at": EARLY,
    }


def frozen_records() -> list[JsonObject]:
    return [
        work_item("second", ["first"]),
        phase("planner-eval", PLAN_TIME, "in_progress"),
        effort("afterward", LATE, "Later"),
        work_item("first"),
        effort("workflow", EARLY),
    ]


@pytest.fixture
def source(tmp_path: Path) -> tuple[Path, str]:
    path = tmp_path / "source"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.email", "t@example.com")
    git(path, "config", "user.name", "t")
    (path / "a.txt").write_text("base\n")
    (path / ".canon").mkdir()
    (path / ".canon" / "store-binding.json").write_text('{"store":"global"}\n')
    git(path, "add", "-A")
    git(path, "commit", "-qm", "base")
    base = git(path, "rev-parse", "HEAD")
    git(path, "tag", "base-tag", base)
    git(path, "branch", "side", base)
    (path / "a.txt").write_text("later\n")
    (path / "b.txt").write_text("later\n")
    git(path, "add", "-A")
    git(path, "commit", "-qm", "later")
    return path, base


def test_fixture_lists_only_frozen_records_and_refuses_writes(
    source: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base = source
    monkeypatch.delenv("CANON_STORE", raising=False)
    global_store_path = repo.parent / "global-store"
    backend = open_backend(global_store_path)
    installed = discover()
    init_store(backend, sorted(installed), installed)
    monkeypatch.setenv("ORCHESTRA_STORE", str(global_store_path))
    monkeypatch.setenv("EVAL_MARKER", "kept")
    before_refs = git(repo, "for-each-ref")
    real_store = open_backend(global_store_path, read_only=True)
    before = real_record_count(real_store)
    monkeypatch.setenv("GIT_DIR", str(repo / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(repo))
    with call_fixture(repo, base, frozen_records(), plan_time=PLAN_TIME) as (tree, env):
        assert env["CANON_READONLY"] == "1"
        assert env["EVAL_MARKER"] == "kept"
        assert env["PATH"] == os.environ["PATH"]
        assert "ORCHESTRA_STORE" not in env
        assert "GIT_DIR" not in env
        assert "GIT_WORK_TREE" not in env
        store = Path(env["CANON_STORE"])
        assert store.is_dir()
        assert tree not in store.parents
        assert (tree / "a.txt").read_text() == "base\n"
        assert not (tree / "b.txt").exists()
        assert git(tree, "rev-parse", "HEAD") == base
        assert git(tree, "status", "--porcelain") == ""
        assert git(tree, "for-each-ref") == ""
        assert git(tree, "remote") == ""
        detached = Git(tree, env=env).run("symbolic-ref", "-q", "HEAD")
        assert detached.returncode != 0
        config = git(tree, "config", "--local", "--list").splitlines()
        assert "maintenance.auto=false" in config
        assert "gc.auto=0" in config
        source_objects = {
            path.stat().st_ino for path in (repo / ".git" / "objects").rglob("*") if path.is_file()
        }
        tree_objects = {
            path.stat().st_ino for path in (tree / ".git" / "objects").rglob("*") if path.is_file()
        }
        assert tree_objects
        assert not source_objects & tree_objects
        later_revision = git(repo, "rev-parse", "HEAD")
        assert later_revision != base
        hidden_revision = Git(tree, env=env).run("cat-file", "-e", f"{later_revision}^{{commit}}")
        assert hidden_revision.returncode != 0

        listed = canon(tree, env, "list")
        assert listed.returncode == 0, listed.stderr
        payload = json.loads(listed.stdout)
        rows = payload["records"]
        assert payload["count"] == 4
        assert {(row["record_type"], row["subject"]) for row in rows} == {
            ("score:effort", "workflow"),
            ("score:phase", "planner-eval"),
            ("score:work-item", "first"),
            ("score:work-item", "second"),
        }
        assert all(row["recorded_at"] <= PLAN_TIME for row in rows)
        phase_row = next(row for row in rows if row["subject"] == "planner-eval")
        assert phase_row["lifecycle_state"] == "in_progress"
        assert phase_row["payload"] == {"title": "Planner eval", "ordinal": 1, "effort": "workflow"}
        second = next(row for row in rows if row["subject"] == "second")
        assert second["payload"]["depends_on"] == ["first"]
        until = canon(tree, env, "list", "--until", PLAN_TIME)
        assert until.returncode == 0, until.stderr
        until_rows = json.loads(until.stdout)["records"]
        assert {row["subject"] for row in until_rows} == {row["subject"] for row in rows}

        created = canon(
            tree,
            env,
            "create",
            "--type",
            "score:effort",
            "--subject",
            "leaked",
            "--set",
            "goal=Nope",
        )
        assert created.returncode != 0
        assert json.loads(created.stdout)["error"] == "read_only"
        assert real_record_count(real_store) == before
        held_tree = tree
        held_store = store
    assert not held_tree.exists()
    assert not held_store.exists()
    assert real_record_count(real_store) == before
    assert git(repo, "for-each-ref") == before_refs
    assert git(repo, "status", "--porcelain") == ""


def test_fixture_rejects_frozen_record_without_recorded_at(source: tuple[Path, str]) -> None:
    repo, base = source
    record = effort("workflow", EARLY)
    del record["recorded_at"]

    with (
        pytest.raises(StoreError, match="workflow: recorded_at is required"),
        call_fixture(repo, base, [record], plan_time=PLAN_TIME),
    ):
        pytest.fail("fixture accepted a record without recorded_at")


def test_checkout_ignores_inherited_git_repository_overrides(
    source: tuple[Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, base = source
    current = git(repo, "rev-parse", "HEAD")
    monkeypatch.setenv("GIT_DIR", str(repo / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(repo))
    monkeypatch.setenv("GIT_INDEX_FILE", str(repo / ".git/index"))
    tree = _checkout(repo, base, tmp_path / "tree")
    clean_env = _clean_git_env()
    assert (tree / "a.txt").read_text() == "base\n"
    assert Git(repo, env=clean_env).text("rev-parse", "HEAD").strip() == current
    assert Git(repo, env=clean_env).text("status", "--porcelain") == ""


def test_dangling_reference_raises_before_the_scripted_model_run(
    source: tuple[Path, str],
) -> None:
    repo, base = source
    run = ScriptedRun(Model, {}, Model.min_version)
    dangling = [phase("planner-eval", EARLY, "planned")]
    missing: JsonObject = {"title": "Planner eval", "ordinal": 1, "effort": "missing-effort"}
    dangling[0]["payload"] = missing
    with (
        pytest.raises(ValidationError, match="missing-effort"),
        call_fixture(repo, base, dangling, plan_time=PLAN_TIME) as (tree, env),
    ):
        run(
            ["model", "--print"],
            cwd=tree,
            input="plan",
            timeout=1,
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
    assert run.calls == []


def test_reference_cycle_raises_before_the_scripted_model_run(
    source: tuple[Path, str],
) -> None:
    repo, base = source
    run = ScriptedRun(Model, {}, Model.min_version)
    records = [
        effort("workflow", EARLY),
        phase("planner-eval", EARLY, "planned"),
        work_item("first", ["second"]),
        work_item("second", ["first"]),
    ]
    with (
        pytest.raises(ValidationError, match="reference cycle"),
        call_fixture(repo, base, records, plan_time=PLAN_TIME) as (tree, env),
    ):
        run(
            ["model", "--print"],
            cwd=tree,
            input="plan",
            timeout=1,
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
    assert run.calls == []

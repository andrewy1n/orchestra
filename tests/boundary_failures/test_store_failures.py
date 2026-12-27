from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra.canon.backend import open_backend
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from tests.boundary_failures.conftest import GIT_STDERR, Inject

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    built = make_project(tmp_path / "repo")
    seed_effort(built)
    return built


def _orchestra(project: Project, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", *args],
        capture_output=True,
        text=True,
        cwd=project.project_root,
        env={**os.environ, "PYTHONPATH": str(REPO)},
    )


def _assert_store_failure(
    result: subprocess.CompletedProcess[str], command: str, problem: str, code: int = 2
) -> None:
    assert result.returncode == code, result.stdout + result.stderr
    assert result.stderr.startswith(f"orchestra {command}: store error: "), result.stderr
    assert problem in result.stderr
    assert "Traceback" not in result.stderr
    assert "No artifact store" not in result.stderr


def _write_config(content: bytes) -> Callable[[Path], None]:
    def damage(store: Path) -> None:
        (store / "config.json").write_bytes(content)

    return damage


def _remove_database(store: Path) -> None:
    for path in store.glob("canon.db*"):
        path.unlink()


def _garbage_database(store: Path) -> None:
    _remove_database(store)
    (store / "canon.db").write_bytes(b"not a database " * 100)


MALFORMED_CONFIGS = [
    pytest.param(b"{not json", "malformed JSON in config.json", id="invalid-json"),
    pytest.param(b"\xff\xfe\x00", "malformed JSON in config.json", id="not-utf8"),
    pytest.param(b"[]", "config.json must be a JSON object", id="not-an-object"),
    pytest.param(b'{"format": "other"}', "unsupported store format", id="wrong-format"),
    pytest.param(
        b'{"format": "canon/1", "schemas": {}, "backend": "nope"}',
        "unsupported store backend",
        id="unknown-backend",
    ),
]


@pytest.mark.parametrize(("content", "problem"), MALFORMED_CONFIGS)
def test_status_names_a_malformed_store_config(
    project: Project, content: bytes, problem: str
) -> None:
    _write_config(content)(project.store_path)

    _assert_store_failure(_orchestra(project, "status"), "status", problem)


def test_store_ensure_does_not_report_a_malformed_store_as_ready(project: Project) -> None:
    _write_config(b"{not json")(project.store_path)

    result = _orchestra(project, "store", "ensure")

    _assert_store_failure(result, "store ensure", "malformed JSON in config.json")
    assert result.stdout == ""


def test_a_pinned_store_with_a_malformed_config_fails_to_open_for_a_write(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(b"{not json")(project.store_path)
    monkeypatch.setenv("ORCHESTRA_STORE", str(project.project_root))

    result = _orchestra(project, "idea", "a title", "--kind", "deliver")

    _assert_store_failure(result, "idea", "malformed JSON in config.json")


def test_a_store_binding_that_is_not_utf8_is_named(project: Project) -> None:
    (project.store_path / "store-binding.json").write_bytes(b"\xff\xfe")

    result = _orchestra(project, "status")

    assert result.returncode == 2, result.stderr
    assert result.stderr.startswith("orchestra status: store_not_ready: Invalid store binding")
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize(
    ("args", "command"),
    [
        (("status",), "status"),
        (("handoff",), "handoff"),
        (("view", "plan"), "view"),
        (("store", "run", "--", "list", "--type", "score:phase"), "store run"),
        (("store", "ensure"), "store ensure"),
        (("wave", "start", "p1"), "wave start"),
    ],
)
def test_an_unreadable_database_exits_2_with_a_prefixed_message(
    project: Project, args: tuple[str, ...], command: str
) -> None:
    _garbage_database(project.store_path)

    _assert_store_failure(_orchestra(project, *args), command, "file is not a database")


def test_a_database_that_cannot_be_created_exits_2(project: Project) -> None:
    _remove_database(project.store_path)
    (project.store_path / "canon.db").mkdir()

    result = _orchestra(project, "store", "ensure")

    _assert_store_failure(result, "store ensure", "cannot open")


def _rewrite(project: Project, record: Record, payload: JsonObject) -> None:
    changed: Record = {**record, "payload": payload}
    open_backend(project.store_path).write_record(changed, expected_revision=record["revision"])


def _client(project: Project) -> TestClient:
    return TestClient(create_app(project), raise_server_exceptions=False)


def _assert_server_error_names(client: TestClient, path: str, record_id: str) -> None:
    response = client.get(path)
    assert 500 <= response.status_code < 600, response.text
    assert record_id in response.json()["error"]


@pytest.mark.parametrize("path", ["/api/snapshot", "/api/hub", "/api/phase?effort=alpha&phase=p1"])
def test_a_phase_that_breaks_its_schema_is_a_server_error(project: Project, path: str) -> None:
    phase = project.resolve("score:phase", "p1")
    _rewrite(project, phase, {**phase["payload"], "ordinal": "first"})

    _assert_server_error_names(_client(project), path, phase["id"])


@pytest.mark.parametrize("path", ["/api/snapshot", "/api/hub"])
def test_a_check_run_that_breaks_its_schema_is_a_server_error(project: Project, path: str) -> None:
    check = create(
        project,
        "tuner:check-run",
        "unsigned",
        {
            "phase": "p",
            "criterion_id": "c",
            "method": "manual",
            "signed_by": "",
            "result": "pass",
            "effort": "alpha",
            "revision": "abc",
        },
    )
    payload = dict(check["payload"])
    del payload["signed_by"]
    _rewrite(project, check, payload)

    _assert_server_error_names(_client(project), path, check["id"])


@pytest.mark.parametrize(
    ("path", "cause"),
    [
        ("/api/record?id=rec-00000000-0000-0000-0000-000000000000", "unknown record"),
        ("/api/record?id=rec-missing", "unsafe record id 'rec-missing'"),
        ("/api/task?id=rec-missing", "unsafe record id 'rec-missing'"),
        ("/api/deliver?effort=missing&phase=p1", "effort missing not found"),
        ("/api/phase?effort=alpha&phase=missing", "phase missing not found in alpha"),
        ("/api/backlog?effort=alpha&id=rec-missing", "backlog item rec-missing not found"),
    ],
    ids=["record", "invalid-record", "invalid-task", "effort", "phase", "backlog"],
)
def test_an_unknown_item_is_still_not_found(project: Project, path: str, cause: str) -> None:
    response = _client(project).get(path)

    assert response.status_code == 404, response.text
    assert cause in response.json()["error"]


def test_a_failed_git_read_returns_the_cause(project: Project, fail_git: Inject) -> None:
    fail_git("rev-parse", ("--git-common-dir",))

    response = _client(project).get("/api/token")

    assert response.status_code == 500, response.text
    assert "deliver read failed:" in response.json()["error"]
    assert GIT_STDERR in response.json()["error"]

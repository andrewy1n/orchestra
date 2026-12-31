"""HTTP oracles for the web dashboard.

The page is the JSON from GET /api/snapshot. The only write is
POST /api/ideas/<subject>/dismiss on the FastAPI app `dashboard.backend.server.create_app` builds for that store.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path
from subprocess import CompletedProcess

import pytest

pytest.importorskip("fastapi")
import helpers as h
from conftest import REPO_ROOT
from fastapi.testclient import TestClient

sys.path.insert(0, str(REPO_ROOT))
from dashboard.backend.server.app import create_app
from orchestra.canon.project import open_store
from orchestra.composer import idea as idea_commands
from orchestra.views.read import snapshot as snapshot_mod


def _phase(cli, defs, effort: str, subject: str, ordinal: int, *states: str) -> dict:
    record = h.create_generic_record(
        cli,
        defs,
        "score:phase",
        subject=subject,
        extra_payload={"title": f"title of {subject}", "ordinal": ordinal, "effort": effort},
    )
    if states:
        record = h.transition(cli, "score:phase", record, *states)
    return record


def _seed(cli, defs) -> None:
    h.create_generic_record(
        cli,
        defs,
        "score:effort",
        subject="alpha",
        extra_payload={"goal": "ship alpha", "kind": "deliver"},
    )
    _phase(cli, defs, "alpha", "p-work", 1, "in_progress")
    _phase(cli, defs, "alpha", "route-phase", 2, "in_progress")
    _phase(cli, defs, "alpha", "merge-phase", 3, "in_progress", "done")
    h.create_generic_record(
        cli,
        defs,
        "score:work-item",
        subject="task-ready",
        extra_payload={
            "title": "title of task-ready",
            "phase": "p-work",
            "kind": "deliver",
            "assignee": "",
            "effort": "alpha",
            "attempts": 0,
            "estimate_minutes": 0,
        },
    )
    h.create_generic_record(
        cli,
        defs,
        "tuner:finding",
        subject="human-finding",
        extra_payload={
            "claim": "a human must decide",
            "basis": "observed",
            "needs": "human",
            "effort": "alpha",
            "invalidated_when": "decision recorded",
        },
    )
    h.create_generic_record(
        cli,
        defs,
        "tuner:check-run",
        subject="unsigned-check",
        extra_payload={
            "phase": "p",
            "method": "manual",
            "signed_by": "",
            "result": "pass",
            "effort": "alpha",
            "revision": "abc",
        },
    )
    h.create_generic_record(
        cli,
        defs,
        "conductor:landing",
        subject="route-phase",
        extra_payload={
            "phase": "route-phase",
            "effort": "alpha",
            "number": 7,
            "url": "https://github.com/o/r/pull/7",
            "head_sha": "abc",
            "result": "blocked",
        },
    )
    h.create_generic_record(
        cli,
        defs,
        "composer:idea",
        subject="park-me",
        extra_payload={"effort": "alpha", "status": "open", "kind": "deliver", "source": "chat"},
    )


def _backlog_item(snap: snapshot_mod.Snapshot) -> snapshot_mod.BacklogItem:
    matches = [item for view in snap.efforts for item in view.backlog]
    assert len(matches) == 1
    return matches[0]


def _snapshot(target) -> snapshot_mod.Snapshot:
    loaded = None
    try:
        loaded = snapshot_mod.load_snapshot(target)
    except ImportError:
        loaded = None
    assert loaded is not None, "orchestra.views.read.snapshot.load_snapshot is not importable"
    return loaded


@contextmanager
def _running(store):
    target = open_store(store)
    yield (
        TestClient(
            create_app(target),
            base_url="http://localhost",
            client=("127.0.0.1", 12345),
            raise_server_exceptions=False,
        ),
        target,
    )


def _request(
    method: str, client: TestClient, path: str, payload: dict | None = None
) -> tuple[int, bytes]:
    response = client.request(method, path, json=payload, headers={"origin": "http://localhost"})
    return response.status_code, response.content


def _get_json(client: TestClient, path: str) -> dict:
    status, body = _request("GET", client, path)
    assert 200 <= status < 300, (status, body)
    return json.loads(body)


def _post(client: TestClient, path: str, payload: dict) -> int:
    status, _body = _request("POST", client, path, payload)
    return status


def _assert_same_snapshot(payload: dict, snap: snapshot_mod.Snapshot) -> None:
    assert [view["effort"] for view in payload["efforts"]] == [view.effort for view in snap.efforts]
    for raw, view in zip(payload["efforts"], snap.efforts, strict=False):
        assert raw["goal"] == view.goal
        assert [(row["id"], row["subject"]) for row in raw["phases"]] == [
            (row.id, row.subject) for row in view.phases
        ]
        assert [(row["id"], row["subject"], row["status"]) for row in raw["tasks"]] == [
            (row.id, row.subject, row.status) for row in view.tasks
        ]
        assert [(row["id"], row["kind"], row["prompt"]) for row in raw["needs_you"]] == [
            (row.id, row.kind, row.prompt) for row in view.needs_you
        ]
        assert [(row["id"], row["subject"], row["status"]) for row in raw["backlog"]] == [
            (row.id, row.subject, row.status) for row in view.backlog
        ]


@pytest.fixture()
def defs(resolved_contract):
    return h.record_defs_by_id(resolved_contract)


def test_r3_snapshot(store, cli, defs):
    _seed(cli, defs)
    snap = _snapshot(open_store(store))
    assert [item.kind for view in snap.efforts for item in view.needs_you] == ["draft-pr-blockers"]
    assert any(view.phases for view in snap.efforts)
    assert any(view.tasks for view in snap.efforts)
    assert any(view.backlog for view in snap.efforts)
    with _running(store) as (client, _target):
        _assert_same_snapshot(_get_json(client, "/api/snapshot"), snap)


def test_r4_token(store, cli, defs):
    _seed(cli, defs)
    target = open_store(store)
    with _running(store) as (client, served):
        assert Path(served.store_path).resolve() == Path(target.store_path).resolve()
        payload = _get_json(client, "/api/token")
        assert payload["token"] == snapshot_mod.change_token(target)
        assert payload["token"] == _get_json(client, "/api/snapshot")["token"]


def test_r28_idea_dismiss(store, cli, defs, monkeypatch):
    _seed(cli, defs)
    parked = _backlog_item(_snapshot(open_store(store)))
    assert parked.status == "open"
    calls = []

    def spy(target, subject, reason, replaced_by=None):
        calls.append({"target": target, "subject": subject, "reason": reason})

    monkeypatch.setattr(idea_commands, "dismiss", spy)
    with _running(store) as (client, target):
        status = _post(client, f"/api/ideas/{parked.id}/dismiss", {"reason": "wont-do"})
    assert 200 <= status < 300, status
    assert len(calls) == 1
    assert (calls[0]["subject"], calls[0]["reason"]) == (parked.subject, "wont-do")
    assert Path(calls[0]["target"].store_path).resolve() == Path(target.store_path).resolve()


def test_structured_dismissal(
    store: Path,
    cli: Callable[..., CompletedProcess[str]],
    defs: dict[str, dict[str, object]],
) -> None:
    _seed(cli, defs)
    with _running(store) as (client, target):
        item = _backlog_item(_snapshot(target))
        response = client.post(
            f"/api/ideas/{item.subject}/dismiss",
            json={"reason": "wont-do"},
            headers={"origin": "http://localhost"},
        )
        assert response.is_success, response.text
        (successor,) = (
            row
            for row in target.list("composer:idea")
            if item.id in row["relationships"].get("supersedes", [])
        )
        assert successor["payload"]["effort"] == "alpha"
        assert successor["payload"]["source"] == "chat"
        assert successor["payload"]["status"] == "dismissed"
        assert successor["payload"]["dismissed_reason"] == "wont-do"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    os.killpg(proc.pid, signal.SIGTERM)
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=3)


def _fetch(proc: subprocess.Popen, port: int, path: str, err: Path) -> dict:
    url = f"http://127.0.0.1:{port}{path}"
    deadline = time.time() + 120
    last: Exception | None = None
    while time.time() < deadline and proc.poll() is None:
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                return json.loads(response.read())
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last = exc
            time.sleep(0.1)
    raise AssertionError(f"GET {path} failed (exit {proc.poll()}): {last}\n{err.read_text()}")


def test_hub_idea_fields_through_the_web_entry(tmp_path, store, cli):
    script = REPO_ROOT / "dashboard" / "bin" / "web"
    for record_type, subject, payload, body in (
        ("score:effort", "alpha", {"goal": "goal of alpha", "kind": "deliver"}, None),
        ("composer:area", "billing", {"title": "Billing"}, "## Scope\n\nInvoices.\n"),
        ("composer:placement", "alpha", {"area": "billing"}, None),
        (
            "composer:idea",
            "refund-flow",
            {"effort": "alpha", "status": "open", "kind": "evaluate", "labels": ["docs"]},
            "refund flow is broken\n",
        ),
    ):
        args = ["create", "--type", record_type, "--subject", subject]
        args += ["--payload", json.dumps(payload)]
        if body is not None:
            args += ["--body", body]
        result = cli(*args)
        assert result.returncode == 0, result.stdout + result.stderr
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env.pop("UV_PYTHON", None)
    env["CANON_STORE"] = str(store / ".canon")
    port = _free_port()
    err = tmp_path / "err"
    with (tmp_path / "out").open("w") as out, err.open("w") as errfile:
        proc = subprocess.Popen(
            [str(script), "--port", str(port)],
            cwd=str(store),
            env=env,
            stdout=out,
            stderr=errfile,
            text=True,
            start_new_session=True,
        )
        try:
            snapshot = _fetch(proc, port, "/api/snapshot", err)
            alpha = next(view for view in snapshot["efforts"] if view["effort"] == "alpha")
            row = alpha["backlog"][0]
            detail = _fetch(proc, port, f"/api/ideas/{row['id']}", err)
        finally:
            _stop(proc)
    assert (row["kind"], row["labels"], row["area"], row["state"]) == (
        "evaluate",
        ["docs"],
        "billing",
        "open",
    )
    assert (detail["labels"], detail["area"], detail["stage"]) == (["docs"], "billing", "rough")

from __future__ import annotations

import json
import re
import shutil
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from helpers import generic_body, schema_defs

from dashboard.backend.server.app import create_app
from interfaces.interfaces_support import build_store, run_cli
from orchestra.canon.project import open_store

RECORD_ID = re.compile(r"rec-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
REVISION = re.compile(r"sha256:[0-9a-f]{64}")
TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?")
ELAPSED = re.compile(r"\d+ (?:day|hour|minute|second)s? ago")
CHANGE_TOKEN = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")

PHASE_BODY = (
    "## Problem\n\nShip the route.\n\n## Approach\n\nKeep the body.\n\n"
    "## Exit criteria\n\nR1 holds.\n\n## Requirements\n\nR1: the route keeps its body.\n"
)

LISTED_TYPES = (
    "score:effort",
    "score:phase",
    "score:work-item",
    "tuner:check-run",
    "tuner:finding",
    "composer:idea",
    "composer:area",
)

Seed = dict[str, str]


def _create(
    root: Path, record_type: str, subject: str, payload: dict[str, object], body: str = ""
) -> None:
    args = ["create", "--type", record_type, "--subject", subject, "--payload", json.dumps(payload)]
    text = body or generic_body(schema_defs()[record_type])
    if text:
        args.extend(["--body", text])
    result = run_cli(*args, root=root)
    assert result.returncode == 0, result.stdout + result.stderr


def _ids(root: Path) -> Seed:
    labels: Seed = {}
    for record_type in LISTED_TYPES:
        result = run_cli("list", "--type", record_type, root=root)
        assert result.returncode == 0, result.stdout + result.stderr
        for record in json.loads(result.stdout)["records"]:
            label = f"{record_type}:{record['subject']}"
            labels[record["id"]] = label
            labels[record["revision"]] = f"rev:{label}"
    return labels


def _wait_for_next_second() -> None:
    start = int(time.time())
    while int(time.time()) == start:
        time.sleep(0.05)


def _seed(root: Path) -> None:
    _create(root, "score:effort", "alpha", {"goal": "ship alpha", "kind": "deliver"})
    _create(
        root,
        "score:phase",
        "p-one",
        {"title": "first phase", "ordinal": 1, "effort": "alpha", "weight": "light"},
        PHASE_BODY,
    )
    phase = json.loads(run_cli("list", "--type", "score:phase", root=root).stdout)["records"][0]
    transition = run_cli(
        "update",
        "--type",
        "score:phase",
        "--id",
        phase["id"],
        "--transition",
        "in_progress",
        "--expected-revision",
        phase["revision"],
        root=root,
    )
    assert transition.returncode == 0, transition.stdout + transition.stderr
    _create(
        root,
        "score:work-item",
        "t-one",
        {
            "title": "first task",
            "phase": "p-one",
            "kind": "deliver",
            "assignee": "",
            "effort": "alpha",
            "requirements": ["R1"],
        },
    )
    _create(
        root,
        "tuner:check-run",
        "unsigned-check",
        {
            "criterion_id": "R1",
            "method": "manual",
            "signed_by": "",
            "result": "pass",
            "effort": "alpha",
            "phase": "p-one",
            "revision": "abc",
        },
    )
    _wait_for_next_second()
    _create(
        root,
        "tuner:finding",
        "human-finding",
        {
            "claim": "a human must decide",
            "basis": "observed",
            "needs": "human",
            "effort": "alpha",
            "invalidated_when": "decision recorded",
        },
    )
    _create(root, "composer:area", "billing", {"title": "Billing"}, "## Scope\n\nInvoices.")
    _wait_for_next_second()
    _create(
        root,
        "composer:idea",
        "park-me",
        {
            "effort": "alpha",
            "status": "open",
            "kind": "deliver",
            "source": "chat",
            "phase": "p-one",
        },
        "Park this idea.\n",
    )


@pytest.fixture(scope="module")
def served() -> Iterator[tuple[TestClient, Seed, Path]]:
    root = build_store()
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("ORCHESTRA_SIGNED_BY", "route-signer")
        try:
            _seed(root)
            labels = _ids(root)
            client = TestClient(create_app(open_store(root)), raise_server_exceptions=False)
            yield client, labels, root
        finally:
            shutil.rmtree(root, ignore_errors=True)


def _normalizer(labels: Seed, root: Path) -> Callable[[object], object]:
    def text(value: str) -> str:
        if CHANGE_TOKEN.match(value):
            return "<token>"
        value = value.replace(str(root), "<store>")
        value = RECORD_ID.sub(lambda m: f"<{labels.get(m.group(0), 'unknown-id')}>", value)
        value = REVISION.sub(lambda m: f"<{labels.get(m.group(0), 'unknown-revision')}>", value)
        return ELAPSED.sub("<elapsed>", TIMESTAMP.sub("<timestamp>", value))

    def walk(value: object) -> object:
        if isinstance(value, dict):
            return {text(str(key)): walk(item) for key, item in value.items()}
        if isinstance(value, list):
            return [walk(item) for item in value]
        if isinstance(value, str):
            return text(value)
        return value

    return walk


def _id_of(labels: Seed, label: str) -> str:
    matches = [key for key, value in labels.items() if value == label]
    assert len(matches) == 1, (label, matches)
    return matches[0]


CASES: dict[str, tuple[str, Callable[[Seed], dict[str, str]]]] = {
    "architecture": ("/api/architecture", lambda _l: {"revision": "a" * 40}),
    "error-architecture-unknown-scope": ("/api/architecture", lambda _l: {"component": "nope"}),
    "error-architecture-two-scopes": (
        "/api/architecture",
        lambda _l: {"area": "x", "component": "y"},
    ),
    "token": ("/api/token", lambda _l: {}),
    "snapshot": ("/api/snapshot", lambda _l: {}),
    "areas": ("/api/areas", lambda _l: {}),
    "ideas-index": ("/api/ideas", lambda _l: {}),
    "product": ("/api/product", lambda _l: {}),
    "hub": ("/api/hub", lambda _l: {}),
    "phase": ("/api/phase", lambda _l: {"effort": "alpha", "phase": "p-one"}),
    "task": ("/api/task", lambda labels: {"id": _id_of(labels, "score:work-item:t-one")}),
    "journal": ("/api/journal", lambda _l: {"effort": "alpha"}),
    "record": ("/api/record", lambda labels: {"id": _id_of(labels, "tuner:finding:human-finding")}),
    "requirement": (
        "/api/requirement",
        lambda _l: {"effort": "alpha", "phase": "p-one", "id": "R1"},
    ),
    "needs": (
        "/api/needs",
        lambda labels: {"effort": "alpha", "id": _id_of(labels, "tuner:finding:human-finding")},
    ),
    "backlog": (
        "/api/backlog",
        lambda labels: {"effort": "alpha", "id": _id_of(labels, "composer:idea:park-me")},
    ),
    "error-task-unknown": ("/api/task", lambda _l: {"id": "rec-missing"}),
    "error-phase-unknown": ("/api/phase", lambda _l: {"effort": "alpha", "phase": "no-such-phase"}),
    "error-record-unknown": ("/api/record", lambda _l: {"id": "rec-missing"}),
    "journal-unknown-effort": ("/api/journal", lambda _l: {"effort": "no-such-effort"}),
    "requirement-unknown-phase": (
        "/api/requirement",
        lambda _l: {"effort": "alpha", "phase": "no-such-phase", "id": "R1"},
    ),
    "error-needs-unknown": ("/api/needs", lambda _l: {"effort": "alpha", "id": "rec-missing"}),
    "error-backlog-unknown": ("/api/backlog", lambda _l: {"effort": "alpha", "id": "rec-missing"}),
    "error-phase-missing-param": ("/api/phase", lambda _l: {"effort": "alpha"}),
}


def _pins(path: Path) -> dict[str, object]:
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise TypeError(f"{path} must contain an object")
    pins: dict[str, object] = {}
    for key, value in loaded.items():
        if not isinstance(key, str):
            raise TypeError(f"{path} keys must be strings")
        pins[key] = value
    return pins


_PIN_DIR = Path(__file__).resolve().parent
EXPECTED: dict[str, object] = _pins(
    _PIN_DIR.parents[1] / "dashboard/frontend/src/testing/fixtures/http_pins.json"
)
EXPECTED.update(_pins(_PIN_DIR / "fixtures/http_pins.json"))


@pytest.mark.parametrize("name", sorted(CASES))
def test_get_route_matches_recorded_response(
    name: str, served: tuple[TestClient, Seed, Path]
) -> None:
    client, labels, root = served
    path, params = CASES[name]
    response = client.get(path, params=params(labels))
    observed = _normalizer(labels, root)({"status": response.status_code, "body": response.json()})
    assert observed == EXPECTED[name]


def test_every_get_route_has_a_case(served: tuple[TestClient, Seed, Path]) -> None:
    _client, _labels, root = served
    routes = {
        route.path
        for route in create_app(open_store(root)).routes
        if isinstance(route, APIRoute)
        and route.path.startswith("/api/")
        and "GET" in (route.methods or set())
    }
    assert routes <= {path for path, _params in CASES.values()}


def _transition(root: Path, record_type: str, subject: str, state: str) -> None:
    record = next(
        item
        for item in json.loads(run_cli("list", "--type", record_type, root=root).stdout)["records"]
        if item["subject"] == subject
    )
    result = run_cli(
        "update",
        "--type",
        record_type,
        "--id",
        record["id"],
        "--transition",
        state,
        "--expected-revision",
        record["revision"],
        root=root,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _seed_phase_rows(root: Path) -> None:
    _create(root, "score:effort", "alpha", {"goal": "ship alpha", "kind": "deliver"})
    _create(
        root,
        "score:milestone",
        "m-one",
        {"title": "Milestone one", "ordinal": 2, "effort": "alpha"},
    )
    _create(
        root,
        "score:milestone",
        "m-two",
        {"title": "Milestone two", "ordinal": 1, "effort": "alpha"},
    )
    _create(root, "score:milestone", "m-empty", {"title": "Empty", "ordinal": 3, "effort": "alpha"})
    _create(
        root, "score:milestone", "m-done", {"title": "Shipped", "ordinal": 4, "effort": "alpha"}
    )
    phases = (
        ("p-live", 1, "m-one"),
        ("p-done", 2, "m-done"),
        ("p-plain", 3, None),
        ("p-wait", 4, "m-two"),
    )
    for subject, ordinal, milestone in phases:
        payload: dict[str, object] = {"title": subject, "ordinal": ordinal, "effort": "alpha"}
        if milestone:
            payload["milestone"] = milestone
        _create(root, "score:phase", subject, payload)
        _transition(root, "score:phase", subject, "in_progress")
    tasks = (
        ("live-a", "p-live", "inline", 10),
        ("live-b", "p-live", "inline", 15),
        ("live-c", "p-live", "inline", None),
        ("wait-a", "p-wait", "subagent", 40),
        ("plain-a", "p-plain", "subagent", 0),
        ("plain-b", "p-plain", "subagent", 30),
    )
    for subject, phase, executor, estimate in tasks:
        payload = {
            "title": subject,
            "phase": phase,
            "kind": "deliver",
            "assignee": "",
            "effort": "alpha",
            "executor": executor,
        }
        if estimate is not None:
            payload["estimate_minutes"] = estimate
        _create(root, "score:work-item", subject, payload)
    _create(
        root,
        "score:work-item",
        "done-a",
        {
            "title": "done-a",
            "phase": "p-done",
            "kind": "deliver",
            "assignee": "",
            "effort": "alpha",
        },
    )
    for state in ("in_progress", "done"):
        _transition(root, "score:work-item", "done-a", state)
    _transition(root, "score:phase", "p-done", "done")
    _create(
        root,
        "tuner:check-run",
        "wait-a-run",
        {
            "phase": "p",
            "criterion_id": "wait-a",
            "method": "manual",
            "signed_by": "",
            "result": "pass",
            "effort": "alpha",
            "revision": "abc",
        },
    )
    _create(
        root,
        "tuner:check-run",
        "p-live-suite",
        {
            "phase": "p",
            "criterion_id": "suite",
            "method": "check",
            "signed_by": "",
            "result": "pass",
            "effort": "alpha",
            "revision": "abcdef0123456789",
            "evidence_kind": "integration",
        },
    )
    _create(
        root,
        "tuner:check-run",
        "p-plain-tier2",
        {
            "phase": "p",
            "criterion_id": "suite",
            "method": "check",
            "signed_by": "",
            "result": "fail",
            "effort": "alpha",
            "revision": "deadbeef0000",
            "evidence_kind": "integration",
        },
    )
    _create(
        root,
        "tuner:check-run",
        "p-wait-suite",
        {
            "phase": "p",
            "criterion_id": "suite",
            "method": "check",
            "signed_by": "",
            "result": "blocked",
            "effort": "alpha",
            "revision": "1234567890ab",
            "evidence_kind": "integration",
        },
        "suite-running in worktree",
    )


PHASE_ROW_FIELDS = (
    "subject",
    "title",
    "ordinal",
    "state",
    "done",
    "total",
    "in_progress",
    "awaiting_signoff",
    "elapsed_minutes",
    "unset_estimates",
    "suite",
    "milestone",
    "milestone_title",
)


def _phase_row(
    subject: str,
    ordinal: int,
    state: str,
    done: int,
    total: int,
    awaiting_signoff: bool,
    elapsed_minutes: int | None,
    unset_estimates: int,
    suite: str,
    milestone: str,
    milestone_title: str,
) -> dict[str, object]:
    return {
        "subject": subject,
        "title": subject,
        "ordinal": ordinal,
        "state": state,
        "done": done,
        "total": total,
        "in_progress": [],
        "awaiting_signoff": awaiting_signoff,
        "elapsed_minutes": elapsed_minutes,
        "unset_estimates": unset_estimates,
        "suite": suite,
        "milestone": milestone,
        "milestone_title": milestone_title,
    }


PHASE_ROWS_EXPECTED = [
    _phase_row("p-plain", 3, "in_progress", 0, 2, False, 30, 0, "suite fail@deadbee", "", ""),
    _phase_row(
        "p-wait", 4, "in_progress", 0, 1, False, 40, 0, "suite running", "m-two", "Milestone two"
    ),
    _phase_row(
        "p-live", 1, "in_progress", 0, 3, False, 25, 1, "suite ok@abcdef0", "m-one", "Milestone one"
    ),
    _phase_row("p-done", 2, "done", 1, 1, False, None, 1, "", "m-done", "Shipped"),
]

MILESTONE_ROWS_EXPECTED = [
    {
        "subject": "m-two",
        "title": "Milestone two",
        "ordinal": 1,
        "state": "in_progress",
        "done": 0,
        "total": 1,
    },
    {
        "subject": "m-one",
        "title": "Milestone one",
        "ordinal": 2,
        "state": "in_progress",
        "done": 0,
        "total": 1,
    },
    {
        "subject": "m-empty",
        "title": "Empty",
        "ordinal": 3,
        "state": "planned",
        "done": 0,
        "total": 0,
    },
    {"subject": "m-done", "title": "Shipped", "ordinal": 4, "state": "done", "done": 1, "total": 1},
]


def test_phase_rows_and_milestones_route_pins() -> None:
    root = build_store()
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("ORCHESTRA_SIGNED_BY", "route-signer")
            _seed_phase_rows(root)
            client = TestClient(create_app(open_store(root)), raise_server_exceptions=False)
            response = client.get("/api/snapshot")
        assert response.status_code == 200, response.text
        effort = next(item for item in response.json()["efforts"] if item["effort"] == "alpha")
        phases = [{key: row[key] for key in PHASE_ROW_FIELDS} for row in effort["phases"]]
        milestones = [
            {key: row[key] for key in ("subject", "title", "ordinal", "state", "done", "total")}
            for row in effort["milestones"]
        ]
        assert phases == PHASE_ROWS_EXPECTED
        assert milestones == MILESTONE_ROWS_EXPECTED
    finally:
        shutil.rmtree(root, ignore_errors=True)


LIGHT_PHASE_BODY = (
    "## Problem\n\np.\n\n## Approach\n\na.\n\n## Exit criteria\n\ne.\n\n"
    "## Requirements\n\nR1: light one.\nR2: light two.\n"
)
FULL_PHASE_BODY = (
    "## Problem\n\np.\n\n## Approach\n\na.\n\n## Exit criteria\n\ne.\n\n"
    "## Requirements\n\nR1: first text.\nR2: second text.\nR3: third text.\n"
)
OTHER_PHASE_BODY = (
    "## Problem\n\np.\n\n## Approach\n\na.\n\n## Exit criteria\n\ne.\n\n"
    "## Requirements\n\nR1: other text.\n"
)


def _evidence_check(
    root: Path,
    subject: str,
    criterion: str,
    result: str,
    phase: str,
    extra: dict[str, object] | None = None,
) -> None:
    _create(
        root,
        "tuner:check-run",
        subject,
        {
            "phase": phase,
            "criterion_id": criterion,
            "method": "check",
            "signed_by": "",
            "result": result,
            "effort": "alpha",
            "revision": "abc",
            **(extra or {}),
        },
    )


def _seed_phase_evidence(root: Path) -> None:
    _create(root, "score:effort", "alpha", {"goal": "ship alpha", "kind": "deliver"})
    phases: tuple[tuple[str, int, dict[str, object], str], ...] = (
        ("ev-full", 1, {"weight": "light"}, FULL_PHASE_BODY),
        ("ev-light", 2, {"weight": "light"}, LIGHT_PHASE_BODY),
        ("ev-other", 3, {"weight": "light"}, OTHER_PHASE_BODY),
    )
    for subject, ordinal, payload, body in phases:
        _create(
            root,
            "score:phase",
            subject,
            {"title": subject, "ordinal": ordinal, "effort": "alpha", **payload},
            body,
        )
        _transition(root, "score:phase", subject, "in_progress")
    for subject, phase, requirements, done in (
        ("t-a", "ev-full", ["R1", "R1", "R2"], True),
        ("t-b", "ev-full", ["R1"], False),
        ("t-c", "ev-other", ["R1"], False),
        ("t-d", "ev-light", ["R1"], True),
    ):
        payload: dict[str, object] = {
            "title": subject,
            "phase": phase,
            "kind": "deliver",
            "assignee": "",
            "effort": "alpha",
            "requirements": requirements,
        }
        _create(root, "score:work-item", subject, payload)
        if done:
            _transition(root, "score:work-item", subject, "in_progress")
            _transition(root, "score:work-item", subject, "done")
    _evidence_check(root, "run-r1", "R1", "pass", "ev-full", {"evidence_kind": "unit"})
    _evidence_check(root, "run-r2", "R2", "pass", "ev-full")
    _evidence_check(root, "run-light", "R1", "pass", "ev-light")
    _evidence_check(root, "run-other", "R1", "fail", "ev-other")


def _check_view(check: dict[str, object] | None) -> dict[str, object] | None:
    if check is None:
        return None
    return {key: check[key] for key in ("method", "result", "evidence_kind", "signed_by")}


def _evidence_pin(root: Path, phase: str) -> dict[str, object]:
    client = TestClient(create_app(open_store(root)), raise_server_exceptions=False)
    response = client.get("/api/phase", params={"effort": "alpha", "phase": phase})
    assert response.status_code == 200, response.text
    detail = response.json()["detail"]
    evidence = detail["evidence"]
    if evidence is None:
        return {"structured": detail["structured"], "evidence": None}
    return {
        "structured": detail["structured"],
        "weight": evidence["weight"],
        "release_ready": evidence["release_ready"],
        "release_state": evidence["release_state"],
        "integration": evidence["integration"],
        "decisions": evidence["decisions"],
        "non_goals": evidence["non_goals"],
        "requirements": [
            {
                **{
                    key: row[key]
                    for key in (
                        "id",
                        "text",
                        "status",
                        "next",
                        "tasks",
                        "tasks_done",
                        "confidence",
                        "check_kind",
                    )
                },
                "latest_check": _check_view(row["latest_check"]),
                "has_check_at": row["check_at"] is not None,
            }
            for row in evidence["requirements"]
        ],
    }


def _requirement_pin(root: Path, phase: str, requirement: str) -> dict[str, object]:
    client = TestClient(create_app(open_store(root)), raise_server_exceptions=False)
    response = client.get(
        "/api/requirement", params={"effort": "alpha", "phase": phase, "id": requirement}
    )
    assert response.status_code == 200, response.text
    detail = response.json()["detail"]
    return {
        "text": detail["text"],
        "status": detail["status"],
        "next": detail["next"],
        "decisions": detail["decisions"],
        "tasks": [[row["subject"], row["status"]] for row in detail["tasks"]],
        "acceptances": [
            [row["subject"], _check_view(row["check"])] for row in detail["acceptances"]
        ],
        "assessments": [
            [row["status"], row["level"], row["next"], row["confidence"]]
            for row in detail["assessments"]
        ],
    }


PHASE_EVIDENCE_EXPECTED: dict[str, object] = _pins(_PIN_DIR / "fixtures/phase_evidence.json")


def test_requirement_phase_evidence_route_pins() -> None:
    root = build_store()
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("ORCHESTRA_SIGNED_BY", "route-signer")
            _seed_phase_evidence(root)
            got = {
                "full": _evidence_pin(root, "ev-full"),
                "light": _evidence_pin(root, "ev-light"),
                "other": _evidence_pin(root, "ev-other"),
                "full-r1": _requirement_pin(root, "ev-full", "R1"),
                "full-r2": _requirement_pin(root, "ev-full", "R2"),
                "full-r3": _requirement_pin(root, "ev-full", "R3"),
                "light-r1": _requirement_pin(root, "ev-light", "R1"),
                "other-r1": _requirement_pin(root, "ev-other", "R1"),
            }
        assert got == PHASE_EVIDENCE_EXPECTED
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _seed_backlog_items(root: Path) -> None:
    _create(root, "score:effort", "alpha", {"goal": "ship alpha", "kind": "deliver"})
    _create(root, "score:effort", "beta", {"goal": "ship beta", "kind": "deliver"})
    _create(root, "composer:area", "billing", {"title": "Billing"}, "## Scope\n\nInvoices.")
    _create(root, "composer:placement", "alpha", {"area": "billing"})
    for subject, effort, status in (
        ("zeta-idea", "alpha", "open"),
        ("alpha-idea", "alpha", "open"),
        ("promoted-idea", "alpha", "promoted"),
        ("dismissed-idea", "alpha", "dismissed"),
        ("other-idea", "beta", "open"),
    ):
        _create(
            root,
            "composer:idea",
            subject,
            {
                "effort": effort,
                "status": status,
                "kind": "deliver",
                "source": "chat",
                "phase": "",
                **({"dismissed_reason": "unrecorded"} if status == "dismissed" else {}),
            },
            f"Text of {subject}.\n",
        )


def test_snapshot_backlog_and_area_route_pins() -> None:
    root = build_store()
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("ORCHESTRA_SIGNED_BY", "route-signer")
            _seed_backlog_items(root)
            client = TestClient(create_app(open_store(root)), raise_server_exceptions=False)
            snapshot = client.get("/api/snapshot")
        assert snapshot.status_code == 200, snapshot.text
        effort = next(item for item in snapshot.json()["efforts"] if item["effort"] == "alpha")
        assert effort["area"] == "billing"
        assert [(item["subject"], item["text"], item["status"]) for item in effort["backlog"]] == [
            ("alpha-idea", "Text of alpha-idea.", "open"),
            ("zeta-idea", "Text of zeta-idea.", "open"),
        ]
    finally:
        shutil.rmtree(root, ignore_errors=True)

"""The workflow, the handoff views and the dashboard report one stage and one reason per phase."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from canon_support import create
from conductor_support import EFFORT, PHASE, Cli, Phase, green_worktree, ready_for_verify
from conductor_support import seed as seed_phase
from conftest import git
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra import cli as orchestra_cli
from orchestra.canon.project import open_store

OTHER_HEAD = "b" * 40
GITHUB_PR = "github-pr"
GATE_PREFIX = "human gate: "
HANDOFF_LINE = re.compile(
    rf"^- \*\*{PHASE}\*\*: .*?stage: (?P<stage>\w+)(?: \((?P<reason>.*)\))? _\(id: ", re.MULTILINE
)


@dataclass(frozen=True)
class Seen:
    stage: str | None
    reason: str


@dataclass(frozen=True)
class Case:
    build: Callable[[Phase], None]
    landing: tuple[str, ...]
    expected: Seen
    adapter: str = ""


def _reviewed_head(phase: Phase) -> str:
    return git(phase.repo / ".worktrees" / PHASE, "rev-parse", "HEAD").stdout.strip()


def _proof(phase: Phase) -> None:
    phase.create(
        "conductor:proof-packet",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "revision": _reviewed_head(phase),
            "base": "main",
            "kind": "claims",
        },
        "## Look\nl\n\n## Machine\nm\n\n## Attention\nnone\n\n## Diff\nno tree change\n",
    )


def _landing(phase: Phase, result: str, head: str | None = None) -> None:
    phase.create(
        "conductor:landing",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "number": 7,
            "url": "https://github.com/o/r/pull/7",
            "head_sha": _reviewed_head(phase) if head is None else head,
            "result": result,
        },
    )


def _use_adapter(phase: Phase, adapter: str) -> None:
    path = phase.store / "orchestra.toml"
    path.write_text(path.read_text() + f'\n[land]\nadapter = "{adapter}"\n', encoding="utf-8")


def _blocked(phase: Phase) -> None:
    create(
        open_store(phase.store),
        "tuner:finding",
        "hold",
        {
            "claim": "A person must decide",
            "basis": "observed",
            "invalidated_when": "the person decides",
            "effort": EFFORT,
            "needs": "human",
        },
    )


def _stale_proof(phase: Phase) -> None:
    _proof(phase)
    _landing(phase, "success", OTHER_HEAD)


def _failed_landing(phase: Phase) -> None:
    _proof(phase)
    _landing(phase, "fail")


def _landed(phase: Phase) -> None:
    _proof(phase)
    _landing(phase, "success")


def _merged(phase: Phase) -> None:
    _landed(phase)
    git(phase.repo, "merge", "-q", "phase/x")


CASES: dict[str, Case] = {
    "blocked": Case(_blocked, (), Seen("verify", f"{GATE_PREFIX}hold")),
    "stale-proof": Case(_stale_proof, (), Seen("verify", "analyze")),
    "failed-landing": Case(_failed_landing, (), Seen("verify", "analyze")),
    "failed-landing-github-pr": Case(
        _failed_landing, (), Seen("verify", "analyze"), adapter=GITHUB_PR
    ),
    "landed-unmerged": Case(_landed, ("Branch: phase/x",), Seen("verify", "analyze")),
    "merged": Case(_merged, ("Branch: phase/x",), Seen("verify", "analyze")),
    "missing-branch": Case(_landed, (), Seen("verify", "analyze")),
    "git-read-failure": Case(
        _landed, ("Branch: phase/x", "Base: no-such-base"), Seen("verify", "analyze")
    ),
    "closed": Case(_merged, ("Branch: phase/x",), Seen(None, "")),
}


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> str:
    capsys.readouterr()
    assert orchestra_cli.main(list(argv)) == 0
    return capsys.readouterr().out


def _handoff(capsys: pytest.CaptureFixture[str]) -> Seen:
    found = HANDOFF_LINE.search(_run(capsys, "handoff"))
    if found is None:
        return Seen(None, "")
    return Seen(found["stage"], found["reason"] or "")


def _hub(client: TestClient) -> Seen:
    cards = [
        card for card in client.get("/api/hub").json()["active_phases"] if card["subject"] == PHASE
    ]
    if not cards:
        return Seen(None, "")
    [card] = cards
    progress = card["progress"]
    assert card["step"] == progress["current"]
    return Seen(progress["current"] or None, progress["reason"])


def _phase_page(client: TestClient) -> Seen:
    response = client.get("/api/phase", params={"effort": EFFORT, "phase": PHASE})
    assert response.status_code == 200, response.text
    evidence = response.json()["detail"]["evidence"]
    return Seen(evidence["stage"] or None, evidence["stage_reason"])


def _build(store: Path, cli: Cli, name: str, monkeypatch: pytest.MonkeyPatch) -> tuple[Case, Phase]:
    case = CASES[name]
    phase = seed_phase(store, cli, landing_lines=case.landing)
    ready_for_verify(phase)
    green_worktree(phase)
    if case.adapter:
        _use_adapter(phase, case.adapter)
    case.build(phase)
    project = open_store(store)
    record = project.resolve("score:phase", PHASE)
    for transition in ("in_progress", *(("done",) if name == "closed" else ())):
        record = project.update(record["id"], record_type="score:phase", transition=transition)
    monkeypatch.chdir(store)
    return case, phase


@pytest.mark.parametrize("name", CASES)
def test_workflow_handoff_and_dashboard_report_the_same_stage(
    name: str,
    store: Path,
    cli: Cli,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case, _ = _build(store, cli, name, monkeypatch)
    client = TestClient(create_app(open_store(store)))

    seen = {
        "handoff": _handoff(capsys).stage,
        "hub": _hub(client).stage,
        "phase page": _phase_page(client).stage,
    }

    assert seen == dict.fromkeys(seen, case.expected.stage)


@pytest.mark.parametrize("name", CASES)
def test_workflow_handoff_and_dashboard_report_the_same_reason(
    name: str,
    store: Path,
    cli: Cli,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case, _ = _build(store, cli, name, monkeypatch)
    client = TestClient(create_app(open_store(store)))

    assert _handoff(capsys).reason == case.expected.reason
    assert _hub(client).reason == case.expected.reason
    assert _phase_page(client).reason == case.expected.reason


def test_light_phase_body_edit_does_not_reopen_spec(
    store: Path,
    cli: Cli,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    phase = seed_phase(store, cli)
    ready_for_verify(phase)
    project = open_store(store)
    record = project.resolve("score:phase", PHASE)
    project.update(
        record["id"],
        record_type="score:phase",
        transition="in_progress",
        body=(record.get("body") or "").replace("Preserve the contract.", "Change the contract."),
    )
    monkeypatch.chdir(store)
    client = TestClient(create_app(open_store(store)))

    seen = {
        "handoff": _handoff(capsys).stage,
        "hub": _hub(client).stage,
        "phase page": _phase_page(client).stage,
    }

    assert len(set(seen.values())) == 1
    assert seen["handoff"] != "spec"
    assert open_store(store).list("score:step-review") == []


def test_workflow_start_refuses_without_writing_a_run(
    store: Path,
    cli: Cli,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed_phase(store, cli)
    monkeypatch.chdir(store)
    preview = json.loads(_run(capsys, "workflow", "preview", EFFORT, PHASE, "phase", "--json"))
    capsys.readouterr()
    try:
        code = orchestra_cli.main(
            [
                "workflow",
                "start",
                EFFORT,
                PHASE,
                "phase",
                "--snapshot-token",
                str(preview["snapshot_token"]),
                "--json",
                "--store",
                str(store),
            ]
        )
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    captured = capsys.readouterr()
    assert code != 0
    assert "invalid choice" in captured.err
    assert open_store(store).list("score:run") == []

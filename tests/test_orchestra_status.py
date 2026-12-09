"""Oracles for `orchestra status`: one line per effort, and the total needs-you count with --count."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import helpers as h
import pytest
from canon_support import create
from conftest import REPO_ROOT

from orchestra.canon.project import open_store


def _orchestra(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", *args],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=60,
    )


def _goal(cli, defs, effort: str) -> None:
    h.create_generic_record(
        cli,
        defs,
        "score:effort",
        subject=effort,
        extra_payload={"goal": f"ship {effort}", "kind": "deliver"},
    )


def _work_item(cli, defs, effort: str, subject: str) -> dict:
    return h.create_generic_record(
        cli,
        defs,
        "score:work-item",
        subject=subject,
        extra_payload={
            "title": f"title of {subject}",
            "phase": f"{effort}-phase",
            "kind": "deliver",
            "assignee": "",
            "effort": effort,
        },
    )


@pytest.fixture()
def seeded(store: Path, cli, resolved_contract) -> Path:
    defs = h.record_defs_by_id(resolved_contract)
    _goal(cli, defs, "busy")
    _goal(cli, defs, "calm")
    running = _work_item(cli, defs, "busy", "busy-running")
    h.transition(cli, "score:work-item", running, "in_progress")
    _work_item(cli, defs, "busy", "busy-ready")
    project = open_store(store)
    create(
        project,
        "score:phase",
        "busy-landed",
        {"title": "Landed", "ordinal": 9, "effort": "busy"},
    )
    create(
        project,
        "conductor:landing",
        "busy-landed",
        {
            "phase": "busy-landed",
            "effort": "busy",
            "number": 7,
            "url": "https://github.com/o/r/pull/7",
            "head_sha": "abc",
            "result": "blocked",
        },
    )
    create(project, "composer:idea", "loose-idea", {"status": "open", "kind": "deliver"})
    return store


def test_r9_status_prints_one_line_per_effort(seeded):
    result = _orchestra("status", str(seeded))
    assert result.returncode == 0, result.stdout + result.stderr
    assert sorted(result.stdout.splitlines()) == [
        "busy: running 1, ready 1, needs-you 1",
        "calm: running 0, ready 0, needs-you 0",
    ]


def test_r10_status_count_prints_the_needs_you_count(seeded):
    result = _orchestra("status", "--count", str(seeded))
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout == "2\n"

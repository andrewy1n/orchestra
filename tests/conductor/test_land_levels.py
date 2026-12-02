from __future__ import annotations

import json
from pathlib import Path

import pytest
from conductor_support import PHASE, Cli, Phase, _packet, _review_repo_head, seed
from conftest import git
from test_land_sequence import FakeGh, land_through

from orchestra.canon.types import Record

LAND_LEVEL = """
[land]
adapter = "github-pr"
merge = "human"

[levels.land]
trigger = "land"
budget = 60
checks = [{checks}]
"""


def _check(check_id: str, command: str, gate: str, timeout: int | None = None) -> str:
    lines = [
        f"[checks.{check_id}]",
        'kind = "static"',
        f"command = '{command}'",
        f'gate = "{gate}"',
    ]
    if timeout:
        lines.append(f"timeout = {timeout}")
    return "\n".join(lines) + "\n\n"


def _configure(
    phase: Phase, checks: dict[str, tuple[str, str]], timeout: int | None = None
) -> None:
    body = "".join(_check(name, cmd, gate, timeout) for name, (cmd, gate) in checks.items())
    listed = ", ".join(f'"{name}"' for name in checks)
    with (phase.repo / "orchestra.toml").open("a", encoding="utf-8") as policy:
        policy.write("\n" + body + LAND_LEVEL.format(checks=listed))
    git(phase.repo, "add", "orchestra.toml")
    git(phase.repo, "commit", "-qm", "land level")
    _review_repo_head(phase)
    _packet(phase)


def _check_runs(phase: Phase, trigger: str = "land") -> dict[str, Record]:
    result = phase.cli("list", "--type", "tuner:check-run", "--subject", PHASE)
    assert result.returncode == 0, result.stdout + result.stderr
    records: list[Record] = json.loads(result.stdout)["records"]
    return {
        str(r["payload"]["check"]): r for r in records if r["payload"].get("trigger") == trigger
    }


@pytest.fixture
def phase(store: Path, cli: Cli) -> Phase:
    return seed(store, cli)


def test_land_runs_before_push_every_land_check(phase: Phase, tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    _configure(
        phase,
        {
            "first": (f"echo first >> {marker}", "block"),
            "second": (f"echo second >> {marker}", "advise"),
        },
    )
    gh = FakeGh()

    result = land_through(phase, gh)

    assert marker.exists()
    assert marker.read_text().split() == ["first", "second"]
    assert result.result == "success"
    assert len(gh.pushed) == 1


def test_land_check_runs_before_push_in_order(phase: Phase, tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    _configure(phase, {"first": (f"touch {marker}", "block")})
    seen: list[bool] = []

    class Gh(FakeGh):
        def push_branch(self, remote: str, branch: str) -> None:
            seen.append(marker.exists())
            super().push_branch(remote, branch)

    land_through(phase, Gh())

    assert seen == [True]


def test_blocking_failure_stops_push_and_names_the_check(
    phase: Phase, capsys: pytest.CaptureFixture[str]
) -> None:
    _configure(phase, {"gate-lint": ("exit 3", "block")})
    gh = FakeGh()

    result = land_through(phase, gh)

    assert result.result == "fail"
    assert gh.pushed == []
    assert gh.created == []
    assert [check.name for check in result.checks] == ["gate-lint"]
    assert "gate-lint" in capsys.readouterr().err


def test_blocking_timeout_stops_push_and_names_the_check(phase: Phase) -> None:
    _configure(phase, {"slow-check": ("sleep 5", "block")}, timeout=1)
    gh = FakeGh()

    result = land_through(phase, gh)

    assert result.result == "fail"
    assert gh.pushed == []
    assert [check.name for check in result.checks] == ["slow-check"]


def test_advisory_failure_reports_and_proceeds_to_push(
    phase: Phase, capsys: pytest.CaptureFixture[str]
) -> None:
    _configure(phase, {"soft-check": ("exit 1", "advise")})
    gh = FakeGh()

    result = land_through(phase, gh)

    assert result.result == "success"
    assert len(gh.pushed) == 1
    assert "soft-check" in capsys.readouterr().err


def test_land_writes_a_check_run_per_check(phase: Phase) -> None:
    _configure(
        phase,
        {"good": ("true", "block"), "soft": ("exit 1", "advise")},
    )

    land_through(phase, FakeGh())

    runs = _check_runs(phase)
    assert set(runs) == {"good", "soft"}
    assert runs["good"]["payload"]["result"] == "pass"
    assert runs["soft"]["payload"]["result"] == "fail"
    assert runs["good"]["payload"]["revision"] == _review_repo_head(phase)


def test_blocking_failure_still_writes_its_check_run(phase: Phase) -> None:
    _configure(phase, {"gate-lint": ("exit 3", "block")})

    land_through(phase, FakeGh())

    runs = _check_runs(phase)
    assert runs["gate-lint"]["payload"]["result"] == "fail"
    assert runs["gate-lint"]["payload"]["exit_code"] == 3


def test_dirty_tree_stops_land_before_any_check_runs(phase: Phase, tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    _configure(phase, {"first": (f"touch {marker}", "block")})
    (phase.repo / "uncommitted.txt").write_text("dirty\n", encoding="utf-8")
    gh = FakeGh()

    result = land_through(phase, gh)

    assert result.result == "fail"
    assert [check.name for check in result.checks] == ["clean work tree"]
    assert not marker.exists()
    assert gh.pushed == []

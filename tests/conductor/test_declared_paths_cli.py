from __future__ import annotations

import json
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort
from interfaces.interfaces_support import invoke

from orchestra.canon.project import open_store
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.conductor.landing.landing import repair_branch
from orchestra.conductor.verification.review.protected_paths import declared_paths
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.score.planning.protected_paths import is_broad

BLUEPRINT_REASON = "the blueprint protected_paths cover the declared paths"

ALWAYS_HUMAN = [
    ".claude/gate-protected-paths.txt",
    ".claude/hooks/gate_file_guard.py",
    ".claude/settings.json",
]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    seed_effort(make_project(tmp_path), "payments", "stripe")
    return tmp_path


def _declare(root: Path, *lines: str) -> None:
    project = open_store(root)
    phase = project.resolve("score:phase", "stripe")
    body = f"{str(phase.get('body', '')).rstrip()}\n\n## Protected paths\n\n" + "\n".join(lines)
    project.update(phase["id"], body=body + "\n")


def _approve(root: Path) -> None:
    project = open_store(root)
    phase = project.resolve("score:phase", "stripe")
    payload = phase["payload"]
    assert isinstance(payload, dict)
    effort = payload.get("effort")
    assert isinstance(effort, str)
    contract = "- **R1:** Preserve the contract."
    protected_paths: list[JsonValue] = []
    for pattern in declared_paths(str(phase.get("body") or "")):
        if not is_broad(pattern):
            protected_paths.append(pattern)
    requirements: list[JsonValue] = ["R1"]
    payload: JsonObject = {
        "phase": "stripe",
        "effort": effort,
        "domain": "general",
        "requirements": requirements,
        "protected_paths": protected_paths,
        "contract_sha256": compute_contract_sha256(contract),
    }
    project.create(
        record_type="score:blueprint",
        subject="stripe-blueprint",
        payload=payload,
        body=f"## Contract\n\n{contract}\n\n## Implementation Plan\n\nShip it.\n",
    )


def _json(root: Path, *argv: str) -> dict:
    result = invoke("orchestra", ["declared-paths", *argv, "--json"], root)
    assert result.code == 0, result.err
    return json.loads(result.out)


def test_prints_declared_patterns_one_per_line(root: Path) -> None:
    _declare(root, "config/app.toml", ".claude/hooks/**")
    _approve(root)
    result = invoke("orchestra", ["declared-paths", "stripe"], root)
    assert result.code == 0, result.err
    assert result.out.splitlines() == ["config/app.toml", ".claude/hooks/**"]


def test_prints_nothing_when_nothing_is_declared(root: Path) -> None:
    result = invoke("orchestra", ["declared-paths", "stripe"], root)
    assert result.code == 0, result.err
    assert result.out == ""


def test_drops_broad_declarations(root: Path) -> None:
    _declare(root, "**", ".claude/**", "tests/**", "config/app.toml")
    _approve(root)
    result = invoke("orchestra", ["declared-paths", "stripe"], root)
    assert result.out.splitlines() == ["config/app.toml"]


@pytest.mark.parametrize(
    "guard_path",
    ALWAYS_HUMAN,
)
def test_drops_always_human_paths(root: Path, guard_path: str) -> None:
    _declare(root, guard_path, "config/app.toml")
    _approve(root)
    result = invoke("orchestra", ["declared-paths", "stripe"], root)
    assert result.out.splitlines() == ["config/app.toml"]


def test_unknown_phase_fails_with_message(root: Path) -> None:
    result = invoke("orchestra", ["declared-paths", "missing"], root)
    assert result.code != 0
    assert "missing" in result.err


def test_declared_paths_plain_prints_only_allowed_paths(root: Path) -> None:
    _declare(root, "config/app.toml", ".githooks/pre-commit")
    result = invoke("orchestra", ["declared-paths", "stripe"], root)
    assert result.code == 0, result.err
    assert result.out == ""
    _approve(root)
    result = invoke("orchestra", ["declared-paths", "stripe"], root)
    assert result.out.splitlines() == ["config/app.toml", ".githooks/pre-commit"]


def test_declared_paths_json_current_approval_lists_allowed_paths(root: Path) -> None:
    _declare(root, "config/app.toml", ".githooks/pre-commit", "**")
    _approve(root)
    assert _json(root, "stripe") == {
        "phase": "stripe",
        "approval": "current",
        "reason": BLUEPRINT_REASON,
        "declared": ["config/app.toml", ".githooks/pre-commit"],
        "allowed": ["config/app.toml", ".githooks/pre-commit"],
        "always_human": ALWAYS_HUMAN,
    }


def test_declared_paths_json_missing_approval_has_empty_allowed(root: Path) -> None:
    _declare(root, "config/app.toml")
    data = _json(root, "stripe")
    assert data["approval"] == "missing"
    assert data["declared"] == ["config/app.toml"]
    assert data["allowed"] == []


def test_declared_paths_json_blueprint_is_current_without_step_review(root: Path) -> None:
    _declare(root, "config/app.toml", "**")
    _approve(root)
    project = open_store(root)
    assert project.list("score:step-review") == []
    phase = project.resolve("score:phase", "stripe")
    project.update(phase["id"], body=f"{str(phase.get('body', '')).rstrip()}\nconfig/other.toml\n")
    assert _json(root, "stripe") == {
        "phase": "stripe",
        "approval": "current",
        "reason": BLUEPRINT_REASON,
        "declared": ["config/app.toml"],
        "allowed": ["config/app.toml"],
        "always_human": ALWAYS_HUMAN,
    }


def test_declared_paths_json_always_human_declared_is_not_allowed(root: Path) -> None:
    _declare(root, ".claude/settings.json", "config/app.toml")
    _approve(root)
    data = _json(root, "stripe")
    assert data["approval"] == "current"
    assert data["allowed"] == ["config/app.toml"]


@pytest.mark.parametrize(
    "branch",
    ["phase/stripe", "task/stripe/approval-command", repair_branch("stripe", 1, "lane-1")],
)
def test_declared_paths_json_branch_resolves_phase(root: Path, branch: str) -> None:
    _declare(root, "config/app.toml")
    _approve(root)
    data = _json(root, "--branch", branch)
    assert data["phase"] == "stripe"
    assert data["allowed"] == ["config/app.toml"]


def test_declared_paths_json_unknown_branch_name_exits_1(root: Path) -> None:
    result = invoke("orchestra", ["declared-paths", "--branch", "feature/stripe", "--json"], root)
    assert result.code == 1
    assert "feature/stripe" in result.err


def test_declared_paths_json_unknown_phase_exits_1(root: Path) -> None:
    result = invoke("orchestra", ["declared-paths", "missing", "--json"], root)
    assert result.code == 1
    assert "missing" in result.err


def test_declared_paths_json_missing_approval_names_the_blueprint(root: Path) -> None:
    _declare(root, "config/app.toml")
    data = _json(root, "stripe")
    assert "blueprint protected_paths" in str(data["reason"])
    assert data["reason"] != BLUEPRINT_REASON
    assert data["allowed"] == []

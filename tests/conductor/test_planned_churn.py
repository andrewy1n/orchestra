"""meta-test-churn exempts only deletions the phase plan requires."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from canon_support import create, make_project, seed_effort

from orchestra.canon.project_config import ProjectConfig
from orchestra.tools import Git
from orchestra.tuner.meta.churn import ChurnAuditPlugin
from orchestra.tuner.plugins.api import PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult

_MOVE_PLAN = (
    "## Contract\n\n"
    "- **R1:** Every `test_*.py` file in `tests/` root is moved into `tests/guards/`.\n"
    "- **R5:** `tests/test_assertion_rules.py` is deleted.\n\n"
    "## Implementation Plan\n\nMove the root tests.\n"
)


def _git(root: Path, *args: str) -> str:
    result = Git(root).run("-c", "user.name=meta", "-c", "user.email=meta@example.com", *args)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _write(root: Path, files: Mapping[str, str | None]) -> None:
    for name, text in files.items():
        path = root / name
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _config() -> ProjectConfig:
    return ProjectConfig(
        runner=("pytest",),
        land_adapter="none",
        land_configured=False,
        merge_policy="human",
        verify_config={},
        land_config={},
        replay_technique="unit",
        small_wave_budget_minutes=15,
    )


def _audit(
    tmp_path: Path,
    base: Mapping[str, str | None],
    head: Mapping[str, str | None],
) -> TechniqueResult:
    root = tmp_path / "repo"
    project = make_project(root)
    _git(root, "branch", "-M", "main")
    seed_effort(project, "verify", "layout")
    create(
        project,
        "score:blueprint",
        "layout-blueprint",
        {
            "phase": "layout",
            "effort": "verify",
            "domain": "general",
            "requirements": ["R1", "R5"],
            "template_version": 1,
            "contract_sha256": "sha256:" + "a" * 64,
        },
        _MOVE_PLAN,
    )
    _write(root, {"README.md": "x\n", **base})
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "checkout", "-q", "-b", "feature")
    _write(root, head)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "head")
    result = ChurnAuditPlugin().run(
        _config(),
        PluginContext(
            root=root,
            stage="phase",
            revision=_git(root, "rev-parse", "HEAD"),
            base_revision="main",
            phase_head="HEAD",
            kind="deliver",
            domain="general",
            phase="layout",
        ),
    )
    ChurnAuditPlugin().validate_result(result)
    return result


def test_plan_required_move_and_named_deletion_are_not_churn(tmp_path: Path) -> None:
    result = _audit(
        tmp_path,
        {
            "tests/test_app.py": "def test_app():\n    assert 1\n",
            "tests/test_assertion_rules.py": "def test_rule():\n    assert 1\n",
        },
        {
            "tests/test_app.py": None,
            "tests/guards/test_app.py": "def test_app():\n    assert 1\n",
            "tests/test_assertion_rules.py": None,
        },
    )
    assert result.verdict == "pass"
    assert result.output["deleted_tests"] == []
    assert result.output["required_deletions"] == [
        "tests/test_app.py::test_app",
        "tests/test_assertion_rules.py::test_rule",
    ]


def test_a_deletion_the_plan_did_not_require_still_fails(tmp_path: Path) -> None:
    result = _audit(
        tmp_path,
        {
            "tests/test_app.py": "def test_app():\n    assert 1\n",
            "tests/test_keep.py": "def test_keep():\n    assert 1\n",
        },
        {
            "tests/test_app.py": None,
            "tests/guards/test_app.py": "def test_app():\n    assert 1\n",
            "tests/test_keep.py": None,
        },
    )
    assert result.verdict == "fail"
    assert result.output["deleted_tests"] == ["tests/test_keep.py::test_keep"]
    required = result.output["required_deletions"]
    assert isinstance(required, list)
    assert "tests/test_app.py::test_app" in required

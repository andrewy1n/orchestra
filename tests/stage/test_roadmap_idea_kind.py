from __future__ import annotations

import json
from pathlib import Path

from tests.stage.test_roadmap_view import _create_area, _section, run_orchestra


def _idea(cli, subject: str, area: str, kind: str, labels: list[str]) -> None:
    payload = {"status": "open", "area": area, "kind": kind, "labels": labels}
    result = cli(
        "create",
        "--type",
        "composer:idea",
        "--subject",
        subject,
        "--payload",
        json.dumps(payload),
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _seed(cli) -> None:
    _create_area(cli, "dashboard")
    _create_area(cli, "cli")
    _idea(cli, "slow-query", "dashboard", "evaluate", ["performance"])
    _idea(cli, "new-panel", "dashboard", "deliver", ["docs"])
    _idea(cli, "compare-runs", "cli", "evaluate", ["performance", "tooling"])


def _view(store: Path, *args: str) -> str:
    result = run_orchestra(store, "view", "roadmap", *args)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_roadmap_shows_idea_kind(store, cli):
    _seed(cli)
    text = _view(store)
    dash = _section(text, "dashboard")
    line = next(row for row in dash.splitlines() if "**slow-query**" in row)
    assert "evaluate" in line
    line = next(row for row in dash.splitlines() if "**new-panel**" in row)
    assert "deliver" in line
    cli_block = _section(text, "cli")
    line = next(row for row in cli_block.splitlines() if "**compare-runs**" in row)
    assert "evaluate" in line


def test_roadmap_filters_by_kind(store, cli):
    _seed(cli)
    text = _view(store, "--kind", "evaluate")
    assert "**slow-query**" in _section(text, "dashboard")
    assert "**new-panel**" not in text
    assert "**compare-runs**" in _section(text, "cli")
    assert "## cli" in text
    empty = _view(store, "--kind", "nonexistent-kind")
    assert "## dashboard" in empty
    assert "**slow-query**" not in empty


def test_roadmap_filters_by_label(store, cli):
    _seed(cli)
    text = _view(store, "--label", "performance")
    assert "**slow-query**" in _section(text, "dashboard")
    assert "**compare-runs**" in _section(text, "cli")
    assert "**new-panel**" not in text
    narrow = _view(store, "--label", "tooling")
    assert "**compare-runs**" in narrow
    assert "**slow-query**" not in narrow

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


def test_roadmap_shows_no_idea_kind(store, cli):
    _seed(cli)
    text = _view(store)
    dash = _section(text, "dashboard")
    line = next(row for row in dash.splitlines() if "**slow-query**" in row)
    assert "evaluate" not in line
    assert "kind" not in line
    line = next(row for row in dash.splitlines() if "**new-panel**" in row)
    assert "deliver" not in line


def test_roadmap_has_no_kind_filter(store, cli):
    _seed(cli)
    result = run_orchestra(store, "view", "roadmap", "--kind", "evaluate")
    assert result.returncode != 0
    assert "--kind" in result.stderr


def test_roadmap_filters_by_label(store, cli):
    _seed(cli)
    text = _view(store, "--label", "performance")
    assert "**slow-query**" in _section(text, "dashboard")
    assert "**compare-runs**" in _section(text, "cli")
    assert "**new-panel**" not in text
    narrow = _view(store, "--label", "tooling")
    assert "**compare-runs**" in narrow
    assert "**slow-query**" not in narrow

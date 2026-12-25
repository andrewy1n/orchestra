from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import make_project, seed_effort

from orchestra.cli import main


@pytest.mark.parametrize(
    ("deviations", "summary"),
    [
        (
            "- [plan] Error\n- [code] Changed\n- Legacy",
            "1/2 [plan] (50.0%), 1 without a valid tag excluded.",
        ),
        ("- Legacy", "no deviation is tagged, 1 without a valid tag excluded."),
        ("none", "no deviation is tagged, 0 without a valid tag excluded."),
        (
            "- [typo] Unknown\n- [plan] [code] Two",
            "no deviation is tagged, 2 without a valid tag excluded.",
        ),
    ],
)
def test_plan_only_reports_deviations_from_current_done_phases(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    deviations: str,
    summary: str,
) -> None:
    project = make_project(tmp_path)
    seed_effort(project)
    phase = project.resolve("score:phase", "p1")
    body = phase.get("body") or ""
    old = project.update(
        phase["id"],
        transition="in_progress",
        body=f"{body}\n\n## Outcome\n\n### Deviations\n\n- [env] Old.",
    )
    project.supersede(
        old["id"],
        transition="in_progress",
        body=f"{body}\n\n## Outcome\n\n### Deviations\n\n{deviations}",
    )
    current = project.resolve("score:phase", "p1")
    project.update(current["id"], transition="done")
    monkeypatch.chdir(tmp_path)

    assert main(["view", "plan"]) == 0
    text = capsys.readouterr().out
    assert text.count("Deviation causes:") == 1
    assert f"Goal of alpha\n\nDeviation causes: {summary}" in text
    assert main(["handoff"]) == 0
    assert "Deviation causes:" not in capsys.readouterr().out

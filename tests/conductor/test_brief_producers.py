from __future__ import annotations

from pathlib import Path

from orchestra.conductor.briefs.producers import skipped_lines, step_producers
from orchestra.conductor.briefs.render import Section


def _seed(tmp_path: Path, text: str) -> tuple[dict[str, tuple[Section, ...]], Path]:
    (tmp_path / "seeded.md").write_text(text, encoding="utf-8")
    return {"seed": (Section("seeded"),)}, tmp_path


def test_canon_writes_are_producers(tmp_path: Path) -> None:
    text = (
        "Run:\n\n"
        "```bash\n"
        "canon create --type conductor:assessment \\\n"
        "  --body x\n"
        "canon update --type score:continuity-question --id q\n"
        "canon supersede --type score:work-item --id w\n"
        "canon read --type tuner:finding\n"
        "```\n\n"
        "Inline `canon create --type tuner:finding --body y` works.\n"
    )
    table, source = _seed(tmp_path, text)

    assert step_producers("seed", table=table, source=source) == {
        "conductor:assessment",
        "score:continuity-question",
        "score:work-item",
        "tuner:finding",
    }

    assert {
        "conductor:assessment",
        "conductor:proof-packet",
        "tuner:investigation-observation",
    } <= (step_producers("verify"))
    assert {"score:continuity-question", "tuner:finding"} <= step_producers("land")


def test_orchestra_command_writes_are_producers(tmp_path: Path) -> None:
    text = (
        "```bash\n"
        "orchestra task land {phase} --task t \\\n"
        "  --evidence e\n"
        "```\n\n"
        "Then `orchestra wave end p` and `orchestra verify bind`.\n"
        "Read-only: `orchestra brief x`.\n"
    )
    table, source = _seed(tmp_path, text)

    assert step_producers("seed", table=table, source=source) == {
        "conductor:execution-report",
        "score:work-item",
        "tuner:check-run",
        "score:continuity-question",
        "tuner:evidence-binding",
    }

    assert {"score:work-item", "conductor:execution-report", "tuner:evidence-binding"} <= (
        step_producers("execute")
    )
    assert skipped_lines("execute") == 0

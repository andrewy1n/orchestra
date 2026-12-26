from __future__ import annotations

import json
from pathlib import Path

import pytest
from conductor_support import Cli, progress_of, ready_for_verify, seed

from orchestra.canon.project import open_store
from orchestra.cli import main
from orchestra.conductor.phases.progress import phase_progress

SKILL_BRIEF_SENTENCE = "Do not hardcode a plugin directory or a home checkout in a command."
VALID_SKILLS = (
    "init",
    "triage-ideas",
    "analyze-sessions",
    "maintain",
    "align",
    "plan",
    "deliver",
    "close",
)


def _flat(text: str) -> str:
    return " ".join(text.split())


def _invoke(store: Path, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str, str]:
    try:
        code = main(["workflow", *args, "--store", str(store)])
    except SystemExit as exit_:
        code = exit_.code if isinstance(exit_.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_verify_skill_brief_prints_without_a_phase(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, output, error = _invoke(tmp_path, capsys, "brief", "--skill", "deliver")

    assert code == 0, error
    assert error == ""
    assert output.strip()
    assert SKILL_BRIEF_SENTENCE in _flat(output)
    assert "{phase}" not in output


def test_verify_skill_brief_json_prints_skill_and_brief(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, plain, error = _invoke(tmp_path, capsys, "brief", "--skill", "deliver")
    assert code == 0, error

    code, output, error = _invoke(tmp_path, capsys, "brief", "--skill", "deliver", "--json")

    assert code == 0, error
    parsed = json.loads(output)
    assert set(parsed) == {"skill", "brief"}
    assert parsed["skill"] == "deliver"
    assert parsed["brief"] == plain.removesuffix("\n")


def test_verify_skill_brief_unknown_name_lists_verify(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, output, error = _invoke(tmp_path, capsys, "brief", "--skill", "nope")

    assert code == 2
    assert output == ""
    assert "nope" in error
    for name in VALID_SKILLS:
        assert name in error


def test_review_read_failures_raise_from_phase_progress(
    store: Path, cli: Cli, monkeypatch: pytest.MonkeyPatch
) -> None:
    phase = seed(store, cli)
    ready_for_verify(phase)

    def unreadable(*args: object, **kwargs: object) -> None:
        raise OSError("review evidence unreadable")

    monkeypatch.setattr(phase_progress, "latest_review", unreadable)

    with pytest.raises(OSError, match="review evidence unreadable"):
        progress_of(open_store(phase.store))

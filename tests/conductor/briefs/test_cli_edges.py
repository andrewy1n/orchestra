from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchestra.cli import main

SKILLS = (
    "init",
    "triage-ideas",
    "analyze-sessions",
    "maintain",
    "align",
    "plan",
    "deliver",
    "close",
)


def _invoke(store: Path, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str, str]:
    try:
        code = main(["workflow", *args, "--store", str(store)])
    except SystemExit as exit_:
        code = exit_.code if isinstance(exit_.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _parse_object(output: str) -> dict[str, object]:
    try:
        parsed = json.loads(output)
    except json.JSONDecodeError as exc:
        pytest.fail(f"stdout is not JSON: {exc}: {output[:80]!r}")
    assert isinstance(parsed, dict), parsed
    return parsed


@pytest.mark.parametrize("skill", SKILLS)
def test_skill_brief_json_prints_object(
    skill: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, plain, error = _invoke(tmp_path, capsys, "brief", "--skill", skill)
    assert code == 0, error

    code, output, error = _invoke(tmp_path, capsys, "brief", "--skill", skill, "--json")

    assert code == 0, error
    parsed = _parse_object(output)
    assert set(parsed) == {"skill", "brief"}
    assert parsed["skill"] == skill
    assert parsed["brief"] == plain.removesuffix("\n")


@pytest.mark.parametrize("skill", ["spec", "nope"])
def test_skill_brief_json_unknown_name_exits_2(
    skill: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, output, error = _invoke(tmp_path, capsys, "brief", "--skill", skill, "--json")

    assert code == 2
    assert output == ""
    for name in SKILLS:
        assert name in error

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_suppression_reasons.py"
_NOQA = "#" + " noqa:"
_NOSEMGREP = "#" + " nosemgrep"


def _check(root: Path, line: str) -> subprocess.CompletedProcess[str]:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "sample.py").write_text(f"value = 1  {line}\n", encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(_SCRIPT), "--root", str(root)],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    "line",
    [
        f"{_NOQA} BLE001",
        f"{_NOQA} BLE001 --",
        f"{_NOQA} BLE001 --   ",
        f"{_NOQA} E501, S110",
        f"{_NOQA} TRY400 because",
        f"{_NOQA} S112",
        "#" + " ruff: noqa: BLE001 -- the whole file",
        _NOSEMGREP,
        f"{_NOSEMGREP} -- reason without a rule",
        f"{_NOSEMGREP}: orchestra.fail-loud-except",
        f"{_NOSEMGREP}: orchestra.fail-loud-suppress -- ",
        f"{_NOSEMGREP}: orchestra.shell-true, orchestra.fail-loud-except",
        "#" + " nosem: orchestra.fail-loud-except",
    ],
)
def test_a_suppression_without_a_reason_fails(tmp_path: Path, line: str) -> None:
    result = _check(tmp_path, line)

    assert result.returncode == 1
    assert "sample.py:1" in result.stdout


@pytest.mark.parametrize(
    "line",
    [
        f"{_NOQA} BLE001 -- the reply carries the error",
        f"{_NOQA} F401",
        f"{_NOSEMGREP}: orchestra.fail-loud-except -- an absent file is empty",
        f"{_NOSEMGREP}: semgrep.blocking.orchestra.fail-loud-suppress -- the first error wins",
        f"{_NOSEMGREP}: orchestra.shell-true",
    ],
)
def test_a_reasoned_or_unguarded_suppression_passes(tmp_path: Path, line: str) -> None:
    result = _check(tmp_path, line)

    assert result.returncode == 0, result.stdout


def test_the_repository_gives_a_reason_for_every_suppression() -> None:
    root = _SCRIPT.parents[1]
    result = subprocess.run(
        [sys.executable, str(_SCRIPT), "--root", str(root)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr

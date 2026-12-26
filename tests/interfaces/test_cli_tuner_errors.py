"""Tuner verbs export kit commands and write prefixed error lines."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from orchestra.tuner import cli as tuner_cli
from tests.interfaces.interfaces_support import invoke

BIND = ("bind", "--observation", "o", "--claim", "X", "--base", "a", "--head", "b")


def test_tuner_cli_exports_verify_passthrough_and_plugins() -> None:
    commands = {command.name: command for command in tuner_cli.commands()}

    assert set(commands) == {"verify", "plugins"}
    assert commands["verify"].passthrough is True
    assert commands["plugins"].passthrough is False


@pytest.mark.parametrize(
    ("argv", "prefix", "code"),
    [
        pytest.param(
            ("verify", "verdict", "--at", "HEAD", "c"),
            "orchestra verify verdict:",
            2,
            id="verdict_manifest",
        ),
        pytest.param(
            ("verify", "assertion-red", "missing.json"),
            "orchestra verify assertion-red:",
            2,
            id="assertion_red_unreadable",
        ),
        pytest.param(("verify", "trail"), "orchestra verify trail:", 2, id="trail_no_store"),
        pytest.param(("verify", *BIND), "orchestra verify bind:", 2, id="bind_no_store"),
        pytest.param(
            ("verify", "unbind", "--id", "x"), "orchestra verify unbind:", 2, id="unbind_no_store"
        ),
        pytest.param(
            ("verify", "recheck", "--claim", "X"),
            "orchestra verify recheck:",
            2,
            id="recheck_no_store",
        ),
    ],
)
def test_tuner_error_line_starts_with_the_command_path(
    argv: tuple[str, ...], prefix: str, code: int, bare_dir: Path
) -> None:
    result = invoke("orchestra", list(argv), bare_dir)

    assert result.code == code
    lines = [line for line in result.err.splitlines() if line]
    assert lines
    assert lines[-1].startswith(prefix), result.err


def test_verify_passes_an_unknown_claim_argument_to_the_tuner(bare_dir: Path) -> None:
    result = invoke("orchestra", ["verify", "verdict", "--at", "HEAD", "no-such-claim"], bare_dir)

    assert result.code == 2
    assert "unrecognized arguments" not in result.err
    assert result.err.splitlines()[-1].startswith("orchestra verify verdict:"), result.err


def test_non_passthrough_verb_rejects_an_unknown_flag(bare_dir: Path) -> None:
    result = invoke("orchestra", ["gate", "x", "--bogus"], bare_dir)

    assert result.code == 2
    assert "unrecognized arguments" in result.err


RUNNER = ["python", "-m", "pytest", "{tests}", "--junitxml={report}"]
TEST_ID = "tests/test_a.py::test_a"


@pytest.fixture
def unknown_replay_plugin_repo(tmp_path: Path) -> Path:
    root = tmp_path / "work"
    (root / "tests").mkdir(parents=True)
    (root / ".tuner").mkdir()
    (root / "orchestra.toml").write_text(
        f'[verify.unit]\nrunner = {json.dumps(RUNNER)}\n\n[verify.replay]\ntechnique = "nope"\n'
    )
    (root / ".tuner" / "manifest.json").write_text(
        json.dumps(
            {
                "claims": [{"id": "c1", "text": "s", "tests": [TEST_ID], "oracle_hashes": {}}],
                "amendments": [],
                "runner": RUNNER,
            }
        )
    )
    test_file = root / "tests" / "test_a.py"
    test_file.write_text("def test_a():\n    assert False\n")

    def git(*args: str) -> None:
        identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
        subprocess.run(["git", "-C", str(root), *identity, *args], check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("add", ".")
    git("commit", "-qm", "base")
    test_file.write_text("def test_a():\n    assert True\n")
    git("commit", "-qam", "head")
    return root


@pytest.mark.parametrize(
    ("verb", "tail"),
    [
        pytest.param(("lint", "new-skips"), ("c1",), id="lint_new_skips"),
        pytest.param(("audit",), ("--test", TEST_ID), id="audit"),
    ],
)
def test_unknown_replay_plugin_is_one_clean_error_line(
    verb: tuple[str, ...], tail: tuple[str, ...], unknown_replay_plugin_repo: Path
) -> None:
    argv = ["verify", *verb, "--base", "HEAD~1", "--head", "HEAD", *tail]
    result = invoke("orchestra", argv, unknown_replay_plugin_repo)

    assert result.code == 2
    assert result.out == ""
    lines = result.err.splitlines()
    assert len(lines) == 1, result.err
    assert lines[0].startswith(f"orchestra verify {' '.join(verb)}: ")
    assert "unknown" in lines[0]
    assert "plugin: nope" in lines[0]

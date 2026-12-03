from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from orchestra import cli
from orchestra.tuner.evidence import check_signing

REPO_ROOT = Path(__file__).resolve().parents[2]
MATCHER_REL = "orchestra/conductor/verification/review/path_match.py"
HOOK_FILES = (
    ".claude/hooks/gate_file_guard.py",
    ".claude/gate-protected-paths.txt",
    MATCHER_REL,
    ".githooks/pre-commit",
)
CONFIG = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[checks.gate]
kind = "static"
command = "touch ran-commit-level && test ! -e break-me"

[levels.fast]
trigger = "commit"
budget = 60
checks = ["gate"]
"""
GUARD_MESSAGE = "Protected gate file"


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shim = bin_dir / "orchestra"
    shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m orchestra.cli "$@"\n', encoding="utf-8")
    shim.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    values = dict(os.environ)
    values["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT), values.get("PYTHONPATH", "")]).strip(
        os.pathsep
    )
    values["PATH"] = os.pathsep.join([str(bin_dir), values["PATH"]])
    values["HOME"] = str(home)
    values.pop("GATE_FILES_APPROVED", None)
    values.pop("ORCHESTRA_SIGNING_KEY", None)
    return values


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    for rel in HOOK_FILES:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text((REPO_ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
    (root / ".githooks" / "pre-commit").chmod(0o755)
    (root / "orchestra.toml").write_text(CONFIG, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "--no-verify", "-m", "seed")
    _git(root, "config", "core.hooksPath", ".githooks")
    return root


def _commit(
    root: Path, env: dict[str, str], name: str, **extra: str
) -> subprocess.CompletedProcess[str]:
    target = root / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"{name}\n", encoding="utf-8")
    _git(root, "add", name)
    return subprocess.run(
        ["git", "-C", str(root), "commit", "-q", "-m", name],
        env={**env, **extra},
        capture_output=True,
        text=True,
        check=False,
    )


def test_guard_first_refusal_stops_before_commit_levels(repo: Path, env: dict[str, str]) -> None:
    refused = _commit(repo, env, ".semgrep/rule.yml")
    assert refused.returncode != 0
    assert GUARD_MESSAGE in refused.stderr
    assert not (repo / "ran-commit-level").exists()


def test_guard_first_then_commit_levels_refuse_blocking_failure(
    repo: Path, env: dict[str, str]
) -> None:
    (repo / "break-me").write_text("x\n", encoding="utf-8")
    refused = _commit(repo, env, "a.txt")
    assert refused.returncode != 0
    assert (repo / "ran-commit-level").exists()
    assert GUARD_MESSAGE not in refused.stderr
    assert "gate" in refused.stderr


def test_guard_first_hook_passes_clean_commit_through_levels(
    repo: Path, env: dict[str, str]
) -> None:
    accepted = _commit(repo, env, "a.txt")
    assert accepted.returncode == 0, accepted.stderr
    assert (repo / "ran-commit-level").exists()


def test_guard_first_hook_skips_levels_without_a_commit_level(
    repo: Path, env: dict[str, str]
) -> None:
    (repo / "orchestra.toml").unlink()
    accepted = _commit(repo, env, "a.txt")
    assert accepted.returncode == 0, accepted.stderr
    assert not (repo / "ran-commit-level").exists()


def test_approved_still_runs_levels_when_guard_file_is_staged(
    repo: Path, env: dict[str, str]
) -> None:
    accepted = _commit(repo, env, ".semgrep/rule.yml", GATE_FILES_APPROVED="1")
    assert accepted.returncode == 0, accepted.stderr
    assert (repo / "ran-commit-level").exists()


def test_approved_still_runs_levels_and_blocks_on_failure(repo: Path, env: dict[str, str]) -> None:
    (repo / "break-me").write_text("x\n", encoding="utf-8")
    refused = _commit(repo, env, ".semgrep/rule.yml", GATE_FILES_APPROVED="1")
    assert refused.returncode != 0
    assert (repo / "ran-commit-level").exists()


def _generate_key(directory: Path, name: str) -> tuple[Path, str]:
    key_path = directory / name
    subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(key_path), "-q"],
        check=True,
        capture_output=True,
    )
    public = subprocess.check_output(["ssh-keygen", "-y", "-f", str(key_path)], text=True).strip()
    return key_path, " ".join(public.split()[:2])


def _levels_run(root: Path, capsys: pytest.CaptureFixture[str]) -> list[dict[str, object]]:
    _git(root, "add", "-A")
    code = cli.main(["levels", "run", "--cwd", str(root), "--trigger", "commit"])
    out, err = capsys.readouterr()
    assert code == 0, err
    results = json.loads(out)["results"]
    assert results
    return results


def test_commit_results_signs_with_env_key_verifiable_against_allowed_signers(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    key, blob = _generate_key(tmp_path, "attest")
    monkeypatch.setenv("ORCHESTRA_SIGNING_KEY", str(key))
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    allowed = f'signer namespaces="tuner-check" {blob}\n'.encode()
    for result in _levels_run(repo, capsys):
        assert result.get("signature")
        assert check_signing.verify_result(result, allowed) is True


def test_commit_results_signs_with_default_home_key(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = tmp_path / "home"
    (home / ".config" / "tuner").mkdir(parents=True)
    key, blob = _generate_key(home / ".config" / "tuner", "attest_key")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("ORCHESTRA_SIGNING_KEY", raising=False)
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    allowed = f'signer namespaces="tuner-check" {blob}\n'.encode()
    assert key.is_file()
    for result in _levels_run(repo, capsys):
        assert check_signing.verify_result(result, allowed) is True


def test_commit_results_signs_but_fail_against_other_signer(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    key, _ = _generate_key(tmp_path, "attest")
    _, other = _generate_key(tmp_path, "other")
    monkeypatch.setenv("ORCHESTRA_SIGNING_KEY", str(key))
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    allowed = f'signer namespaces="tuner-check" {other}\n'.encode()
    for result in _levels_run(repo, capsys):
        assert result.get("signature")
        assert check_signing.verify_result(result, allowed) is False


def test_commit_results_unsigned_without_a_key(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("ORCHESTRA_SIGNING_KEY", raising=False)
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    results = _levels_run(repo, capsys)
    for result in results:
        assert not result.get("signature")
        assert result["status"] == "pass"

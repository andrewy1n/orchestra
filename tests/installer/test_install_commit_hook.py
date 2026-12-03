from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from orchestra.stage.install import HOOK_BODY

REPO_ROOT = Path(__file__).resolve().parents[2]
RAN = "ran-commit-level"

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


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )


@pytest.fixture
def shim_bin(tmp_path: Path) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shim = bin_dir / "orchestra"
    shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m orchestra.cli "$@"\n', encoding="utf-8")
    shim.chmod(0o755)
    return bin_dir


@pytest.fixture
def env(tmp_path: Path, shim_bin: Path) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir()
    values = dict(os.environ)
    values["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT), values.get("PYTHONPATH", "")]).strip(
        os.pathsep
    )
    values["PATH"] = os.pathsep.join([str(shim_bin), values["PATH"]])
    values["HOME"] = str(home)
    values["ORCHESTRA_INSTALL_SOURCE"] = str(REPO_ROOT)
    values.pop("GATE_FILES_APPROVED", None)
    values.pop("ORCHESTRA_SIGNING_KEY", None)
    return values


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    (root / "orchestra.toml").write_text(CONFIG, encoding="utf-8")
    _git(root, "add", "orchestra.toml")
    _git(root, "commit", "-q", "--no-verify", "-m", "seed")
    return root


def _install(project: Path, env: dict[str, str], *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "orchestra.cli",
            "install",
            "--only",
            "claude",
            "--home",
            env["HOME"],
            "--copy",
            *extra,
        ],
        cwd=str(project),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _commit(project: Path, env: dict[str, str], name: str) -> subprocess.CompletedProcess[str]:
    (project / name).write_text(f"{name}\n", encoding="utf-8")
    _git(project, "add", name)
    return subprocess.run(
        ["git", "-C", str(project), "commit", "-q", "-m", name],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_install_writes_pre_commit_hook_when_none_exists(
    project: Path, env: dict[str, str]
) -> None:
    proc = _install(project, env)
    assert proc.returncode == 0, proc.stderr
    hook = project / ".git" / "hooks" / "pre-commit"
    assert hook.is_file()
    assert hook.stat().st_mode & stat.S_IXUSR
    assert "orchestra levels run --trigger commit" in hook.read_text(encoding="utf-8")


def test_install_writes_hook_into_configured_hooks_path(project: Path, env: dict[str, str]) -> None:
    _git(project, "config", "core.hooksPath", ".custom-hooks")
    proc = _install(project, env)
    assert proc.returncode == 0, proc.stderr
    hook = project / ".custom-hooks" / "pre-commit"
    assert hook.is_file()
    assert hook.stat().st_mode & stat.S_IXUSR
    assert "orchestra levels run --trigger commit" in hook.read_text(encoding="utf-8")
    assert not (project / ".git" / "hooks" / "pre-commit").exists()


def test_install_never_overwrites_existing_hook_and_reports_skip(
    project: Path, env: dict[str, str]
) -> None:
    hook = project / ".git" / "hooks" / "pre-commit"
    original = "#!/bin/sh\necho custom\n"
    hook.write_text(original, encoding="utf-8")
    hook.chmod(0o755)
    proc = _install(project, env)
    assert proc.returncode == 0, proc.stderr
    assert hook.read_text(encoding="utf-8") == original
    report = (proc.stdout + proc.stderr).lower()
    assert "pre-commit" in report
    assert "skip" in report


def test_installed_hook_refuses_commit_on_blocking_commit_level_failure(
    project: Path, env: dict[str, str]
) -> None:
    assert _install(project, env).returncode == 0
    (project / "break-me").write_text("x\n", encoding="utf-8")
    refused = _commit(project, env, "a.txt")
    assert refused.returncode != 0
    assert (project / RAN).exists()
    assert _git(project, "log", "--format=%s").stdout.split() == ["seed"]


def test_installed_hook_passes_commit_when_commit_levels_pass(
    project: Path, env: dict[str, str]
) -> None:
    assert _install(project, env).returncode == 0
    accepted = _commit(project, env, "a.txt")
    assert accepted.returncode == 0, accepted.stderr
    assert (project / RAN).exists()
    assert _git(project, "rev-parse", "--verify", "-q", "HEAD").returncode == 0


def _bare_repo(tmp_path: Path) -> Path:
    root = tmp_path / "bare"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    return root


def _write_hook(root: Path) -> None:
    hook = root / ".git" / "hooks" / "pre-commit"
    hook.write_text(HOOK_BODY, encoding="utf-8")
    hook.chmod(0o755)


def test_hook_guard_allows_commit_in_repo_without_orchestra_toml(
    tmp_path: Path, env: dict[str, str]
) -> None:
    root = _bare_repo(tmp_path)
    _write_hook(root)
    accepted = _commit(root, env, "a.txt")
    assert accepted.returncode == 0, accepted.stderr
    assert not (root / RAN).exists()


def test_hook_guard_skips_levels_when_toml_declares_no_commit_level(
    tmp_path: Path, env: dict[str, str]
) -> None:
    root = _bare_repo(tmp_path)
    (root / "orchestra.toml").write_text(CONFIG.split("[levels.fast]")[0], encoding="utf-8")
    _git(root, "add", "orchestra.toml")
    _git(root, "commit", "-q", "--no-verify", "-m", "seed")
    _write_hook(root)
    accepted = _commit(root, env, "a.txt")
    assert accepted.returncode == 0, accepted.stderr
    assert not (root / RAN).exists()


def test_hook_guard_runs_levels_when_toml_declares_commit_level(
    tmp_path: Path, env: dict[str, str]
) -> None:
    root = _bare_repo(tmp_path)
    (root / "orchestra.toml").write_text(CONFIG, encoding="utf-8")
    _git(root, "add", "orchestra.toml")
    _git(root, "commit", "-q", "--no-verify", "-m", "seed")
    _write_hook(root)
    (root / "break-me").write_text("x\n", encoding="utf-8")
    refused = _commit(root, env, "a.txt")
    assert refused.returncode != 0
    assert (root / RAN).exists()


def test_install_no_config_repo_writes_no_hook(tmp_path: Path, env: dict[str, str]) -> None:
    root = _bare_repo(tmp_path)
    proc = _install(root, env)
    assert proc.returncode == 0, proc.stderr
    assert not (root / ".git" / "hooks" / "pre-commit").exists()


def test_install_home_scope_writes_no_hook(project: Path, env: dict[str, str]) -> None:
    proc = _install(project, env, "--scope", "global")
    assert proc.returncode == 0, proc.stderr
    assert not (project / ".git" / "hooks" / "pre-commit").exists()

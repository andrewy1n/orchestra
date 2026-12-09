from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
HOOK = REPO_ROOT / ".githooks" / "pre-commit"


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _seed_repo(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _write(root, "src/app.py", "x = 1\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "seed")

    bin_dir = tmp_path / "bare-bin"
    bin_dir.mkdir()
    (bin_dir / "git").symlink_to(shutil.which("git") or "git")
    (bin_dir / "python3").symlink_to(Path(sys.base_prefix) / "bin" / "python3")
    return root, bin_dir


def test_hook_is_executable() -> None:
    assert os.access(HOOK, os.X_OK)


def test_hook_allows_trust_surface_files_without_local_gate_ban(tmp_path: Path) -> None:
    root, bin_dir = _seed_repo(tmp_path)
    for rel in ("orchestra.toml", ".semgrep/rule.yml", ".tuner/baselines/x.json"):
        _write(root, rel, "# updated\n")
        _git(root, "add", rel)
    result = subprocess.run(
        [str(HOOK)],
        cwd=root,
        env={"PATH": str(bin_dir), "HOME": str(root)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_hook_fails_closed_when_commit_levels_declared_and_orchestra_missing(
    tmp_path: Path,
) -> None:
    root, bin_dir = _seed_repo(tmp_path)
    _write(
        root,
        "orchestra.toml",
        '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n'
        '[levels.fast]\ntrigger = "commit"\nbudget = 60\nchecks = []\n',
    )
    result = subprocess.run(
        [str(HOOK)],
        cwd=root,
        env={"PATH": str(bin_dir), "HOME": str(root)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "orchestra is not on PATH" in result.stderr

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from conftest import REPO_ROOT

GO_MOD = "module seeded\n\ngo 1.25\n"
EXISTING = '[verify.unit]\r\nrunner = ["t", "{tests}", "{report}"]\r\n\r\n[checks]\r\n'


def _repo(root: Path, files: dict[str, str]) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    return root


def _init(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", "levels", "init", *args],
        cwd=root,
        capture_output=True,
        text=True,
    )


def test_approval_preview_prints_the_proposal_and_writes_nothing(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"go.mod": GO_MOD})

    result = _init(root)

    assert result.returncode == 0, result.stderr
    assert "[checks.go-test]" in result.stdout
    assert not (root / "orchestra.toml").exists()


def test_approval_write_adds_the_previewed_text(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"go.mod": GO_MOD})
    previewed = _init(root).stdout

    result = _init(root, "--write")

    assert result.returncode == 0, result.stderr
    assert (root / "orchestra.toml").read_text() == previewed
    assert "orchestra install" in result.stderr


def test_approval_runs_from_a_subdirectory_and_writes_at_the_root(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"go.mod": GO_MOD, "sub/a.go": "package sub\n"})

    result = _init(root / "sub", "--write")

    assert result.returncode == 0, result.stderr
    assert (root / "orchestra.toml").is_file()


def test_approval_is_required_by_the_init_skill_before_write() -> None:
    text = (REPO_ROOT / "skills" / "init" / "SKILL.md").read_text()
    preview = text.find("orchestra levels init\n")
    approve = text.find("Wait for the user to approve", preview)
    write = text.find("orchestra levels init --write", approve)

    assert 0 <= preview < approve < write


@pytest.mark.parametrize(("args", "code"), [((), 0), (("--write",), 1)])
def test_an_existing_catalog_is_left_unchanged(
    tmp_path: Path, args: tuple[str, ...], code: int
) -> None:
    root = _repo(tmp_path, {"go.mod": GO_MOD, "orchestra.toml": EXISTING})

    result = _init(root, *args)

    assert result.returncode == code, result.stderr
    assert "already declares" in result.stderr
    assert (root / "orchestra.toml").read_bytes() == EXISTING.encode()


def test_an_existing_config_without_a_catalog_keeps_its_bytes(tmp_path: Path) -> None:
    existing = '# keep me\r\n[land]\r\nadapter = "none"\r\n'
    root = _repo(tmp_path, {"go.mod": GO_MOD, "orchestra.toml": existing})

    result = _init(root, "--write")

    assert result.returncode == 0, result.stderr
    assert (root / "orchestra.toml").read_bytes().startswith(existing.encode())


def test_an_existing_repo_without_a_detected_check_gets_no_file(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"README.md": "x\n"})

    result = _init(root, "--write")

    assert result.returncode == 2
    assert "no check detected" in result.stderr
    assert not (root / "orchestra.toml").exists()

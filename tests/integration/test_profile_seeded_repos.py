"""Adopt one real repo per stack and run its land level. A missing toolchain fails the test."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from orchestra.config.project_config import load_project_config

PYTHON = {
    "pyproject.toml": '[tool.ruff]\n\n[tool.basedpyright]\ntypeCheckingMode = "basic"\n',
    "checks/test_seeded.py": "def test_seeded() -> None:\n    assert 1 + 1 == 2\n",
}
NODE = {
    "package.json": json.dumps(
        {
            "name": "seeded",
            "version": "1.0.0",
            "scripts": {"lint": "node -e 0", "test": "node -e 0", "build": "node -e 0"},
        }
    ),
    "package-lock.json": json.dumps(
        {
            "name": "seeded",
            "version": "1.0.0",
            "lockfileVersion": 3,
            "requires": True,
            "packages": {"": {"name": "seeded", "version": "1.0.0"}},
        }
    ),
}
RUST = {
    "Cargo.toml": '[package]\nname = "seeded"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs": "pub fn one() -> i32 {\n    1\n}\n",
}
GO = {
    "go.mod": "module seeded\n\ngo 1.25\n",
    "one.go": "package seeded\n\nfunc One() int { return 1 }\n",
    "one_test.go": (
        'package seeded\n\nimport "testing"\n\n'
        "func TestOne(t *testing.T) {\n\tif One() != 1 {\n"
        '\t\tt.Fatal("one")\n\t}\n}\n'
    ),
}
IGNORED = "__pycache__/\n.pytest_cache/\n.ruff_cache/\nnode_modules/\ntarget/\n"


def _nested(directory: str, files: dict[str, str]) -> dict[str, str]:
    return {f"{directory}/{name}": text for name, text in files.items()}


SEEDS = {
    "python": (PYTHON, {"python-ruff-check", "python-basedpyright", "python-pytest"}),
    "node": (NODE, {"node-install", "node-lint", "node-test", "node-build"}),
    "rust": (RUST, {"rust-fmt", "rust-clippy", "rust-test"}),
    "go": (GO, {"go-fmt", "go-vet", "go-test"}),
    "mixed": (
        {**PYTHON, **_nested("web", NODE), **_nested("rs", RUST), **_nested("svc", GO)},
        {"python-pytest", "node-test-web", "rust-test-rs", "go-test-svc"},
    ),
}


@pytest.fixture
def env(tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:
    shims = tmp_path_factory.mktemp("shims")
    ruff = shims / "ruff"
    ruff.write_text('#!/bin/sh\nexec uvx ruff@0.13.1 "$@"\n')
    ruff.chmod(0o755)
    inherited = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTEST_ADDOPTS")}
    return {**inherited, "PATH": f"{shims}{os.pathsep}{os.environ['PATH']}"}


def _run(root: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=root, env=env, capture_output=True, text=True)


def _adopt(root: Path, env: dict[str, str], files: dict[str, str]) -> None:
    for name, text in {**files, ".gitignore": IGNORED}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git = ("git", "-c", "user.name=seed", "-c", "user.email=seed@example.invalid")
    assert _run(root, env, *git, "init", "-q").returncode == 0
    assert _run(root, env, *git, "add", "-A").returncode == 0
    adopted = _run(root, env, sys.executable, "-m", "orchestra.cli", "levels", "init", "--write")
    assert adopted.returncode == 0, adopted.stderr
    assert _run(root, env, *git, "add", "-A").returncode == 0
    assert _run(root, env, *git, "commit", "-qm", "seed").returncode == 0


@pytest.mark.parametrize("stack", list(SEEDS))
def test_the_written_profile_loads_and_passes_at_land(
    tmp_path: Path, env: dict[str, str], stack: str
) -> None:
    files, expected = SEEDS[stack]
    _adopt(tmp_path, env, files)
    declared = set(load_project_config(tmp_path).checks)

    result = _run(
        tmp_path,
        env,
        sys.executable,
        "-m",
        "orchestra.cli",
        "levels",
        "run",
        "--trigger",
        "land",
        "--base",
        "HEAD",
    )

    assert result.returncode == 0, result.stdout + result.stderr
    outcomes = {row["check_id"]: row["status"] for row in json.loads(result.stdout)["results"]}
    assert expected <= set(outcomes)
    assert set(outcomes) == {c for c in declared if "install-missing" not in c}
    assert set(outcomes.values()) == {"pass"}, result.stdout

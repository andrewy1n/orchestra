from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchestra.tuner.profiles.contract import Detection, Repository, Setup
from orchestra.tuner.profiles.node import NodeDetector


def _package(**scripts: str) -> str:
    return json.dumps({"scripts": scripts})


def _detect(root: Path, files: dict[str, str], *directories: str) -> Detection:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return NodeDetector().detect(Repository(root, frozenset(files)), directories or ("",))


def test_only_present_scripts_are_proposed_at_their_levels(tmp_path: Path) -> None:
    package = _package(build="b", test="t", lint="l", typecheck="tc", check="c", dev="d")

    detection = _detect(tmp_path, {"package.json": package, "package-lock.json": ""})

    assert [(c.name, c.level, c.command) for c in detection.checks] == [
        ("lint", "commit", "npm run lint"),
        ("typecheck", "task-close", "npm run typecheck"),
        ("check", "task-close", "npm run check"),
        ("test", "phase-verify", "npm run test"),
        ("build", "land", "npm run build"),
    ]
    assert detection.setups == (Setup("node", "", "test -d node_modules || npm ci", "npm ci"),)
    assert {check.setup_dir for check in detection.checks} == {""}


@pytest.mark.parametrize(
    ("lock", "extra", "install", "run"),
    [
        ("pnpm-lock.yaml", {}, "pnpm install --frozen-lockfile", "pnpm run lint"),
        ("yarn.lock", {}, "yarn install --frozen-lockfile", "yarn run lint"),
        ("yarn.lock", {".yarnrc.yml": ""}, "yarn install --immutable", "yarn run lint"),
        ("bun.lock", {}, "bun install --frozen-lockfile", "bun run lint"),
    ],
)
def test_the_lockfile_selects_the_package_manager(
    tmp_path: Path, lock: str, extra: dict[str, str], install: str, run: str
) -> None:
    detection = _detect(tmp_path, {"package.json": _package(lint="l"), lock: "", **extra})

    assert detection.setups[0].full == install
    assert detection.checks[0].command == run


def test_the_default_npm_test_script_is_not_proposed(tmp_path: Path) -> None:
    script = 'echo "Error: no test specified" && exit 1'

    detection = _detect(tmp_path, {"package.json": _package(test=script), "package-lock.json": ""})

    assert detection.checks == ()
    assert detection.setups == ()


def test_a_package_without_a_lockfile_is_skipped_with_a_reason(tmp_path: Path) -> None:
    detection = _detect(tmp_path, {"web/package.json": _package(lint="l")}, "web")

    assert detection.checks == ()
    assert [skip.directory for skip in detection.skipped] == ["web"]
    assert "lockfile" in detection.skipped[0].reason


def test_workspace_members_share_the_root_install(tmp_path: Path) -> None:
    files = {
        "pnpm-lock.yaml": "",
        "packages/a/package.json": _package(lint="l"),
        "packages/b/package.json": _package(test="t"),
    }

    detection = _detect(tmp_path, files, "packages/a", "packages/b")

    assert [setup.directory for setup in detection.setups] == [""]
    assert [(c.directory, c.setup_dir) for c in detection.checks] == [
        ("packages/a", ""),
        ("packages/b", ""),
    ]

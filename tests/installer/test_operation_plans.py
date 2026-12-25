"""Install and removal plans, plus uninstall CLI behavior in temporary homes."""

from __future__ import annotations

import inspect
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from installer.adapters import (
    Adapter,
    ClaudeAdapter,
    CursorAdapter,
    GenericSkillsAdapter,
    NativeAdapter,
    OpenCodeAdapter,
    SkillsCliAdapter,
    build_adapter,
)
from installer.adapters.base import BaseAdapter
from installer.matrix import load_matrix
from installer.model import Plan, Provider

REPO_ROOT = Path(__file__).resolve().parents[2]
MARKER = ".orchestra-install.json"

NPX_STUB = """#!/bin/sh
printf '%s\\n' "$*" >> "$ORCHESTRA_NPX_LOG"
case " $* " in
*" -g "*) target="$HOME" ;;
*) target="$PWD" ;;
esac
for name in ${ORCHESTRA_NPX_INSTALL:-}; do
    mkdir -p "$target/${ORCHESTRA_NPX_TARGET:-.agents/skills}/$name"
    printf 'copied\\n' > "$target/${ORCHESTRA_NPX_TARGET:-.agents/skills}/$name/SKILL.md"
done
exit "${ORCHESTRA_NPX_EXIT:-0}"
"""

HOOKS_PAYLOAD = {
    "hooks": {
        "SessionStart": [
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": "orchestra hook-start",
                        "timeout": 30,
                    }
                ]
            }
        ],
        "Stop": [
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": "orchestra hook-stop",
                        "timeout": 30,
                    }
                ]
            }
        ],
    }
}

CANONICAL_AGENT = """---
name: reviewer
description: >-
  Fixture phase-end reviewer with one restriction set.
mode: subagent
tools: Read, Grep, Glob, Bash
deny: Write, Edit, NotebookEdit
store_writes: false
---

Fixture reviewer body. Read-only and no store writes.
"""


@pytest.fixture()
def source(tmp_path: Path) -> Path:
    root = tmp_path / "source"
    for skill in ("init", "notes"):
        skill_dir = root / "skills" / skill
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: {skill}\ndescription: fixture\n---\n", encoding="utf-8"
        )
        reference = skill_dir / "references"
        reference.mkdir()
        (reference / "ensure-store.md").write_text("shared\n", encoding="utf-8")
    (root / "agents").mkdir()
    (root / "agents" / "reviewer.md").write_text("reviewer\n", encoding="utf-8")
    (root / "agents" / "reviewer.prompt.md").write_text(CANONICAL_AGENT, encoding="utf-8")
    hooks = root / "hosts" / "claude" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "hooks.json").write_text(json.dumps(HOOKS_PAYLOAD) + "\n", encoding="utf-8")
    cursor = root / "hosts" / "cursor"
    cursor.mkdir(parents=True)
    (cursor / "hooks.json").write_text(
        json.dumps({"version": 1, "hooks": {}}) + "\n", encoding="utf-8"
    )
    opencode = root / "hosts" / "opencode"
    opencode.mkdir(parents=True)
    (opencode / "plugin.js").write_text("export const Hooks = {}\n", encoding="utf-8")
    (opencode / "opencode.json").write_text(
        json.dumps({"skills": ["./skills"]}) + "\n", encoding="utf-8"
    )
    return root


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    path = tmp_path / "project"
    path.mkdir()
    return path


@pytest.fixture()
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    return path


def run_install(
    *args: str,
    project: Path,
    source: Path,
    home: Path,
    npx_install: str = "",
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT), env.get("PYTHONPATH", "")]).strip(
        os.pathsep
    )
    env["ORCHESTRA_INSTALL_SOURCE"] = str(source)
    bin_dir = project.parent / "fake-bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "npx"
    stub.write_text(NPX_STUB, encoding="utf-8")
    stub.chmod(0o755)
    env["ORCHESTRA_NPX"] = str(stub)
    env["ORCHESTRA_NPX_LOG"] = str(project.parent / "npx.log")
    env["ORCHESTRA_NPX_EXIT"] = "0"
    env["ORCHESTRA_NPX_INSTALL"] = npx_install
    env["ORCHESTRA_NPX_TARGET"] = ".agents/skills"
    env["HOME"] = str(home)
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", "install", *args],
        cwd=str(project),
        env=env,
        capture_output=True,
        text=True,
    )


def snapshot(root: Path) -> dict[str, str]:
    state: dict[str, str] = {}
    if not root.exists():
        return state
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            state[relative] = "link:" + os.readlink(path)
        elif path.is_file():
            state[relative] = "file:" + path.read_text(encoding="utf-8")
        elif path.is_dir():
            state[relative] = "dir"
    return state


def test_uninstall_dry_run_prints_native_removal_plan_and_keeps_user_files(
    source: Path, project: Path, home: Path
) -> None:
    root = home / ".claude"
    root.mkdir()
    settings = {"permissions": {"allow": ["Bash(git status)"]}}
    (root / "settings.json").write_text(json.dumps(settings) + "\n", encoding="utf-8")
    (root / "user-notes.txt").write_text("keep me\n", encoding="utf-8")

    installed = run_install(
        "--only", "claude", "--home", str(home), "--copy", project=project, source=source, home=home
    )
    assert installed.returncode == 0, installed.stdout + installed.stderr
    before = snapshot(home)

    proc = run_install(
        "--only",
        "claude",
        "--home",
        str(home),
        "--uninstall",
        "--dry-run",
        project=project,
        source=source,
        home=home,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout == (
        f"uninstall claude [symlink/project] -> {root}\n"
        f"  remove {root / 'agents' / 'reviewer.md'}\n"
        f"  remove {root / 'hooks' / 'hooks.json'}\n"
        f"  remove {root / 'skills' / 'init'}\n"
        f"  remove {root / 'skills' / 'notes'}\n"
        f"  remove {root / MARKER}\n"
        "  (dry run; nothing written)\n"
        f"planned 1 provider(s) at {home}\n"
    )
    assert proc.stderr == ""
    assert snapshot(home) == before
    assert (root / "user-notes.txt").read_text(encoding="utf-8") == "keep me\n"
    assert (
        json.loads((root / "settings.json").read_text(encoding="utf-8"))["permissions"]
        == settings["permissions"]
    )
    assert (root / MARKER).is_file()


def test_uninstall_dry_run_prints_skills_cli_removal_plan_and_keeps_user_files(
    source: Path, project: Path, home: Path
) -> None:
    root = home / ".codex"
    root.mkdir()
    (root / "user-config.toml").write_text("keep = true\n", encoding="utf-8")

    installed = run_install(
        "--only",
        "codex",
        "--home",
        str(home),
        project=project,
        source=source,
        home=home,
        npx_install="init notes",
    )
    assert installed.returncode == 0, installed.stdout + installed.stderr
    before = snapshot(home)

    proc = run_install(
        "--only",
        "codex",
        "--home",
        str(home),
        "--uninstall",
        "--dry-run",
        project=project,
        source=source,
        home=home,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout == (
        f"uninstall codex [symlink/project] -> {root}\n"
        f"  remove {root / MARKER}\n"
        "  (dry run; nothing written)\n"
        f"planned 1 provider(s) at {home}\n"
    )
    assert proc.stderr == ""
    assert snapshot(home) == before
    assert (root / "user-config.toml").read_text(encoding="utf-8") == "keep = true\n"
    assert (root / MARKER).is_file()


def test_uninstall_of_a_host_that_is_not_installed_reports_and_exits_zero(
    source: Path, project: Path, home: Path
) -> None:
    proc = run_install(
        "--only",
        "claude",
        "--home",
        str(home),
        "--uninstall",
        project=project,
        source=source,
        home=home,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout == f"not installed: claude -> {home / '.claude'}\n"
    assert proc.stderr == ""
    assert not (home / ".claude" / MARKER).exists()


def test_uninstall_keeps_user_files_and_settings_for_a_native_host(
    source: Path, project: Path, home: Path
) -> None:
    root = home / ".claude"
    root.mkdir()
    settings = {"permissions": {"allow": ["Bash(git status)"]}}
    (root / "settings.json").write_text(json.dumps(settings) + "\n", encoding="utf-8")
    (root / "user-notes.txt").write_text("keep me\n", encoding="utf-8")

    installed = run_install(
        "--only", "claude", "--home", str(home), "--copy", project=project, source=source, home=home
    )
    assert installed.returncode == 0, installed.stdout + installed.stderr

    proc = run_install(
        "--only",
        "claude",
        "--home",
        str(home),
        "--uninstall",
        project=project,
        source=source,
        home=home,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout == (
        f"uninstalled claude -> {root}\n"
        "  removed: skills/notes, skills/init, hooks/hooks.json, agents/reviewer.md, settings.json\n"
    )
    assert not (root / MARKER).exists()
    assert not (root / "skills").exists()
    assert not (root / "agents").exists()
    assert not (root / "hooks").exists()
    assert (root / "user-notes.txt").read_text(encoding="utf-8") == "keep me\n"
    assert json.loads((root / "settings.json").read_text(encoding="utf-8")) == settings


def test_damaged_marker_uninstall_matches_not_installed_and_leaves_files(
    source: Path, project: Path, home: Path
) -> None:
    root = home / ".claude"
    root.mkdir()
    (root / "user-notes.txt").write_text("keep me\n", encoding="utf-8")

    installed = run_install(
        "--only", "claude", "--home", str(home), "--copy", project=project, source=source, home=home
    )
    assert installed.returncode == 0, installed.stdout + installed.stderr
    marker = root / MARKER
    marker.write_text("{not json", encoding="utf-8")
    before = snapshot(home)

    proc = run_install(
        "--only",
        "claude",
        "--home",
        str(home),
        "--uninstall",
        project=project,
        source=source,
        home=home,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout == f"not installed: claude -> {root}\n"
    assert proc.stderr == ""
    assert snapshot(home) == before
    assert marker.read_text(encoding="utf-8") == "{not json"
    assert (root / "user-notes.txt").read_text(encoding="utf-8") == "keep me\n"
    assert (root / "skills" / "init" / "SKILL.md").is_file()


def _npx_stub(tmp_path: Path) -> Path:
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "npx"
    stub.write_text(NPX_STUB, encoding="utf-8")
    stub.chmod(0o755)
    return stub


def test_only_base_adapter_defines_plan_removal() -> None:
    assert "plan_removal" in BaseAdapter.__dict__
    for adapter_cls in (
        GenericSkillsAdapter,
        SkillsCliAdapter,
        NativeAdapter,
        ClaudeAdapter,
        CursorAdapter,
        OpenCodeAdapter,
    ):
        assert "plan_removal" not in adapter_cls.__dict__, adapter_cls.__name__
    assert "uninstall" not in inspect.signature(BaseAdapter.plan).parameters
    assert "uninstall" not in inspect.signature(BaseAdapter.plan_removal).parameters
    assert "uninstall" not in inspect.signature(SkillsCliAdapter.plan).parameters


def test_matrix_adapters_plan_install_and_removal(
    source: Path,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stub = _npx_stub(tmp_path)
    monkeypatch.setenv("ORCHESTRA_NPX", str(stub))
    monkeypatch.setenv("ORCHESTRA_NPX_INSTALL", "init notes")
    monkeypatch.setenv("ORCHESTRA_NPX_TARGET", ".agents/skills")
    monkeypatch.setenv("HOME", str(home))

    providers = load_matrix()
    assert providers
    for provider in providers:
        _assert_adapter_plans(provider, source=source, home=home)


def _assert_adapter_plans(provider: Provider, *, source: Path, home: Path) -> None:
    adapter = build_adapter(
        provider,
        base=home,
        scope="project",
        mode="copy",
        source_root=source,
    )
    assert isinstance(adapter, Adapter)
    assert isinstance(adapter, BaseAdapter)
    assert "uninstall" not in inspect.signature(adapter.plan).parameters
    assert "uninstall" not in inspect.signature(adapter.plan_removal).parameters

    install_plan = adapter.plan()
    assert isinstance(install_plan, Plan)
    assert install_plan.provider.id == provider.id
    assert install_plan.uninstall is False
    assert install_plan.actions
    assert install_plan.actions[-1].kind == "register"
    if provider.native:
        assert install_plan.entries
        assert any(action.kind in {"copy", "write", "merge"} for action in install_plan.actions)
    else:
        assert install_plan.entries == ()
        assert [action.kind for action in install_plan.actions] == ["delegate", "register"]
        assert install_plan.note.startswith("delegate ")

    missing = adapter.plan_removal()
    assert missing.uninstall is True
    assert missing.note == "not installed"
    assert missing.actions == ()
    assert missing.entries == ()

    adapter.apply(install_plan)
    marker = json.loads(adapter.marker.read_text(encoding="utf-8"))
    recorded = tuple(marker["entries"])

    removal = adapter.plan_removal()
    assert removal.provider.id == provider.id
    assert removal.uninstall is True
    assert removal.note == ""
    assert removal.entries == recorded
    assert [action.kind for action in removal.actions] == ["remove"] * (len(recorded) + 1)
    assert tuple(action.destination for action in removal.actions[:-1]) == tuple(
        adapter.root / entry for entry in recorded
    )
    assert removal.actions[-1].destination == adapter.marker
    if provider.native:
        assert recorded
        assert "settings.json" not in recorded
        assert "hooks.json" not in recorded
    else:
        assert recorded == ()

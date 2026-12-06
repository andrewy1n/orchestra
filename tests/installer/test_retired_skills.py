"""Install and upgrade delete retired skill directories the marker never recorded."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from installer.adapters import SkillsCliAdapter, build_adapter
from installer.adapters.base import BaseAdapter
from installer.matrix import load_matrix
from installer.model import RETIRED_SKILLS

_NPX_STUB = """#!/bin/sh
case " $* " in
*" -g "*) target="$HOME" ;;
*) target="$PWD" ;;
esac
for name in ${ORCHESTRA_NPX_INSTALL:-}; do
    mkdir -p "$target/${ORCHESTRA_NPX_TARGET:-.agents/skills}/$name"
    printf 'copied\\n' > "$target/${ORCHESTRA_NPX_TARGET:-.agents/skills}/$name/SKILL.md"
done
exit 0
"""


def test_retired_skill_names() -> None:
    assert RETIRED_SKILLS == (
        "engage",
        "spec",
        "design",
        "tasks",
        "execute",
        "verify",
        "land",
        "run",
    )


def _source(tmp_path: Path, *names: str) -> Path:
    root = tmp_path / "source"
    for name in names:
        skill = root / "skills" / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(f"---\nname: {name}\n---\n", encoding="utf-8")
    return root


def _claude(source: Path, project: Path) -> BaseAdapter:
    providers = {provider.id: provider for provider in load_matrix()}
    adapter = build_adapter(
        providers["claude"],
        base=project,
        scope="project",
        mode="copy",
        source_root=source,
    )
    assert isinstance(adapter, BaseAdapter)
    assert adapter.provider.id == "claude"
    return adapter


def _codex(source: Path, project: Path) -> SkillsCliAdapter:
    providers = {provider.id: provider for provider in load_matrix()}
    adapter = build_adapter(
        providers["codex"],
        base=project,
        scope="project",
        mode="symlink",
        source_root=source,
    )
    assert isinstance(adapter, SkillsCliAdapter)
    return adapter


def _plant_directory(path: Path, text: str) -> None:
    path.mkdir(parents=True)
    (path / "SKILL.md").write_text(text, encoding="utf-8")


def test_native_install_removes_unrecorded_retired_skills(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    source = _source(tmp_path, "init", "engage")
    adapter = _claude(source, project)
    skills = adapter.root / "skills"
    spec = skills / "spec"
    _plant_directory(spec, "old\n")
    target = tmp_path / "land-target"
    _plant_directory(target, "land\n")
    link = skills / "land"
    link.symlink_to(target, target_is_directory=True)
    custom = skills / "custom"
    _plant_directory(custom, "keep\n")
    stray = skills / "execute"
    stray.write_text("not a skill directory\n", encoding="utf-8")

    preview = adapter.verify()
    assert preview.problems == (
        "registration missing",
        "retired skill remains: skills/spec",
        "retired skill remains: skills/land",
    )
    assert spec.is_dir()
    assert link.is_symlink()

    applied = adapter.apply(adapter.plan())
    assert applied.removed == ("skills/spec", "skills/land")
    assert not spec.exists()
    assert not link.is_symlink()
    assert (target / "SKILL.md").read_text(encoding="utf-8") == "land\n"
    assert not (skills / "engage").exists()
    assert (skills / "init" / "SKILL.md").is_file()
    assert (custom / "SKILL.md").read_text(encoding="utf-8") == "keep\n"
    assert stray.read_text(encoding="utf-8") == "not a skill directory\n"
    marker = json.loads(adapter.marker.read_text(encoding="utf-8"))
    assert marker["entries"] == ["skills/init"]
    verified = adapter.verify()
    assert verified.ok, verified.problems


def test_native_upgrade_removes_retired_skills_the_marker_omitted(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    source = _source(tmp_path, "init")
    adapter = _claude(source, project)
    first = adapter.apply(adapter.plan())
    assert first.removed == ()
    recorded = json.loads(adapter.marker.read_text(encoding="utf-8"))
    assert "skills/design" not in recorded["entries"]
    assert "skills/run" not in recorded["entries"]

    design = adapter.root / "skills" / "design"
    _plant_directory(design, "old\n")
    target = tmp_path / "run-target"
    target.mkdir()
    link = adapter.root / "skills" / "run"
    link.symlink_to(target, target_is_directory=True)

    failed = adapter.verify()
    assert failed.problems == (
        "retired skill remains: skills/design",
        "retired skill remains: skills/run",
    )
    assert design.is_dir()
    assert link.is_symlink()

    upgraded = adapter.apply(adapter.plan())
    assert upgraded.removed == ("skills/design", "skills/run")
    assert not design.exists()
    assert not link.is_symlink()
    assert target.is_dir()
    assert (adapter.root / "skills" / "init" / "SKILL.md").is_file()
    verified = adapter.verify()
    assert verified.ok, verified.problems
    marker = json.loads(adapter.marker.read_text(encoding="utf-8"))
    assert "skills/design" not in marker["entries"]
    assert "skills/run" not in marker["entries"]
    assert adapter.apply(adapter.plan()).removed == ()


def test_skills_cli_install_removes_unrecorded_retired_skills(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    source = _source(tmp_path, "init", "engage")
    stub = tmp_path / "npx"
    stub.write_text(_NPX_STUB, encoding="utf-8")
    stub.chmod(0o755)
    monkeypatch.setenv("ORCHESTRA_NPX", str(stub))
    monkeypatch.setenv("ORCHESTRA_NPX_INSTALL", "init engage")

    adapter = _codex(source, project)
    skills = adapter.root / "skills"
    spec = skills / "spec"
    _plant_directory(spec, "old\n")
    target = tmp_path / "land-target"
    _plant_directory(target, "land\n")
    link = skills / "land"
    link.symlink_to(target, target_is_directory=True)
    custom = skills / "custom"
    _plant_directory(custom, "keep\n")

    applied = adapter.apply(adapter.plan())
    shared = project / ".agents" / "skills"
    assert applied.removed == ("skills/spec", "skills/land", ".agents/skills/engage")
    assert not spec.exists()
    assert not link.is_symlink()
    assert (target / "SKILL.md").read_text(encoding="utf-8") == "land\n"
    assert not (shared / "engage").exists()
    assert (shared / "init").is_symlink()
    assert (shared / "init").resolve() == (source / "skills" / "init").resolve()
    assert (custom / "SKILL.md").read_text(encoding="utf-8") == "keep\n"
    marker = json.loads(adapter.marker.read_text(encoding="utf-8"))
    assert marker["entries"] == []
    verified = adapter.verify()
    assert verified.ok, verified.problems


def test_skills_cli_upgrade_fails_verify_until_retired_skills_are_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    source = _source(tmp_path, "init")
    stub = tmp_path / "npx"
    stub.write_text(_NPX_STUB, encoding="utf-8")
    stub.chmod(0o755)
    monkeypatch.setenv("ORCHESTRA_NPX", str(stub))
    monkeypatch.setenv("ORCHESTRA_NPX_INSTALL", "init engage")
    adapter = _codex(source, project)
    assert adapter.apply(adapter.plan()).removed == (".agents/skills/engage",)
    recorded = json.loads(adapter.marker.read_text(encoding="utf-8"))
    assert recorded["entries"] == []

    design = adapter.root / "skills" / "design"
    _plant_directory(design, "old\n")
    shared = project / ".agents" / "skills"
    target = tmp_path / "run-target"
    target.mkdir()
    link = shared / "run"
    link.symlink_to(target, target_is_directory=True)

    failed = adapter.verify()
    assert failed.problems == (
        "retired skill remains: skills/design",
        "retired skill remains: .agents/skills/run",
    )
    assert design.is_dir()
    assert link.is_symlink()

    upgraded = adapter.apply(adapter.plan())
    assert upgraded.removed == (
        "skills/design",
        ".agents/skills/engage",
        ".agents/skills/run",
    )
    assert not design.exists()
    assert not (shared / "engage").exists()
    assert not link.is_symlink()
    assert target.is_dir()
    assert (shared / "init").is_symlink()
    verified = adapter.verify()
    assert verified.ok, verified.problems

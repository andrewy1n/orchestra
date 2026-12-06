"""Install removes retired skills orchestra owns and leaves a foreign skill in place."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from installer.adapters import SkillsCliAdapter, build_adapter
from installer.adapters.base import BaseAdapter
from installer.matrix import load_matrix
from installer.model import RETIRED_FRONTMATTER, RETIRED_SKILLS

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


def test_native_install_removes_owned_retired_skills(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    source = _source(tmp_path, "init", "land")
    adapter = _claude(source, project)
    skills = adapter.root / "skills"
    spec = skills / "spec"
    _plant_directory(spec, RETIRED_FRONTMATTER["spec"] + "\n\nRetired.\n")
    link = skills / "land"
    link.symlink_to(source / "skills" / "land", target_is_directory=True)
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

    applied = adapter.apply(adapter.plan())
    assert applied.removed == ("skills/spec", "skills/land")
    assert not spec.exists()
    assert not link.exists()
    assert (source / "skills" / "land" / "SKILL.md").is_file()
    assert (skills / "init" / "SKILL.md").is_file()
    assert (custom / "SKILL.md").read_text(encoding="utf-8") == "keep\n"
    assert stray.read_text(encoding="utf-8") == "not a skill directory\n"
    marker = json.loads(adapter.marker.read_text(encoding="utf-8"))
    assert marker["entries"] == ["skills/init"]
    verified = adapter.verify()
    assert verified.ok, verified.problems


def test_native_upgrade_removes_a_retired_skill_the_marker_recorded(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    source = _source(tmp_path, "init")
    adapter = _claude(source, project)
    assert adapter.apply(adapter.plan()).removed == ()
    recorded = json.loads(adapter.marker.read_text(encoding="utf-8"))
    recorded["entries"] = ["skills/design", "skills/init"]
    adapter.marker.write_text(json.dumps(recorded), encoding="utf-8")
    design = adapter.root / "skills" / "design"
    _plant_directory(design, "replaced body\n")

    failed = adapter.verify()
    assert "retired skill remains: skills/design" in failed.problems

    upgraded = adapter.apply(adapter.plan())
    assert upgraded.removed == ("skills/design",)
    assert not design.exists()
    assert (adapter.root / "skills" / "init" / "SKILL.md").is_file()
    verified = adapter.verify()
    assert verified.ok, verified.problems


def test_foreign_design_survives_native_install_and_upgrade(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    source = _source(tmp_path, "init")
    adapter = _claude(source, project)
    design = adapter.root / "skills" / "design"
    _plant_directory(design, "mine\n")

    with pytest.raises(ValueError, match="foreign skill named design blocks install"):
        adapter.apply(adapter.plan())
    assert (design / "SKILL.md").read_text(encoding="utf-8") == "mine\n"
    assert not (adapter.root / "skills" / "init").exists()
    assert any("foreign skill named design" in problem for problem in adapter.verify().problems)

    design.rename(tmp_path / "held-design")
    assert adapter.apply(adapter.plan()).removed == ()
    design.parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "held-design").rename(design)
    with pytest.raises(ValueError, match="foreign skill named design blocks install"):
        adapter.apply(adapter.plan())
    assert (design / "SKILL.md").read_text(encoding="utf-8") == "mine\n"
    assert (adapter.root / "skills" / "init" / "SKILL.md").is_file()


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
    monkeypatch.setenv("ORCHESTRA_NPX_INSTALL", "init")

    adapter = _codex(source, project)
    skills = adapter.root / "skills"
    spec = skills / "spec"
    _plant_directory(spec, RETIRED_FRONTMATTER["spec"] + "\n")
    source_land = source / "skills" / "land"
    source_land.mkdir(parents=True)
    (source_land / "SKILL.md").write_text(RETIRED_FRONTMATTER["land"] + "\n", encoding="utf-8")
    link = skills / "land"
    link.symlink_to(source_land, target_is_directory=True)
    custom = skills / "custom"
    _plant_directory(custom, "keep\n")

    applied = adapter.apply(adapter.plan())
    shared = project / ".agents" / "skills"
    assert applied.removed == ("skills/spec", "skills/land")
    assert not spec.exists()
    assert not link.exists()
    assert (source_land / "SKILL.md").is_file()
    assert (shared / "init").is_symlink()
    assert (shared / "init").resolve() == (source / "skills" / "init").resolve()
    assert (custom / "SKILL.md").read_text(encoding="utf-8") == "keep\n"
    marker = json.loads(adapter.marker.read_text(encoding="utf-8"))
    assert marker["entries"] == []
    verified = adapter.verify()
    assert verified.ok, verified.problems


def test_foreign_design_survives_skills_cli_upgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    source = _source(tmp_path, "init")
    stub = tmp_path / "npx"
    stub.write_text(_NPX_STUB, encoding="utf-8")
    stub.chmod(0o755)
    monkeypatch.setenv("ORCHESTRA_NPX", str(stub))
    monkeypatch.setenv("ORCHESTRA_NPX_INSTALL", "init")
    adapter = _codex(source, project)
    assert adapter.apply(adapter.plan()).removed == ()
    shared = project / ".agents" / "skills"
    design = shared / "design"
    _plant_directory(design, "mine\n")

    failed = adapter.verify()
    assert any(
        "foreign skill named design blocks install" in problem for problem in failed.problems
    )
    with pytest.raises(ValueError, match="foreign skill named design blocks install"):
        adapter.apply(adapter.plan())
    assert (design / "SKILL.md").read_text(encoding="utf-8") == "mine\n"
    assert (shared / "init").is_symlink()

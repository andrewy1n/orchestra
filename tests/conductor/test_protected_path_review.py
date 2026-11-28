from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import make_project, seed_effort
from interfaces.interfaces_support import invoke

from orchestra.canon.project import open_store
from orchestra.conductor.verification.review.review_brief import build_review_brief
from orchestra.tools import Git

SECTION = "## Protected paths changed"
PROTECTED_LIST = "# protected\n.claude/hooks/**\nconfig/*.toml\n"


@pytest.fixture
def phase_repo(tmp_path: Path) -> tuple[Path, str]:
    project = make_project(tmp_path)
    seed_effort(project, "payments", "stripe")
    (tmp_path / ".git" / "info" / "exclude").write_text(".canon/\n")
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "gate-protected-paths.txt").write_text(PROTECTED_LIST)
    git = Git(tmp_path)
    git.text("branch", "-M", "main")
    git.text("add", ".claude/gate-protected-paths.txt")
    git.text("commit", "-qm", "Seed protected list")
    base = git.head()
    git.text("switch", "-c", "phase")
    return tmp_path, base


def _commit(root: Path, files: dict[str, str]) -> str:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git = Git(root)
    git.text("add", *files)
    git.text("commit", "-qm", "Change files")
    return git.head()


def _brief(project_root: Path, base: str, head: str) -> str:
    project = open_store(project_root)
    return build_review_brief(
        project,
        project_root,
        base=base,
        phase_head=head,
        phase="stripe",
        suite_refusal="",
        architecture_review=lambda *_: "",
    )


def test_brief_lists_changed_protected_paths(phase_repo: tuple[Path, str]) -> None:
    root, base = phase_repo
    head = _commit(
        root,
        {
            ".claude/hooks/gate.sh": "x\n",
            ".claude/hooks/nested/deep.sh": "x\n",
            "config/app.toml": "x\n",
            "config/sub/app.toml": "x\n",
            "src/app.py": "x\n",
        },
    )
    brief = _brief(root, base, head)
    assert SECTION in brief
    section = brief.split(SECTION, 1)[1]
    for listed in (".claude/hooks/gate.sh", ".claude/hooks/nested/deep.sh", "config/app.toml"):
        assert f"- {listed}" in section
    assert "config/sub/app.toml" not in section
    assert "src/app.py" not in section
    assert "judgment" in section
    assert "needs: human" in section


def test_brief_lists_changed_protected_paths_omits_section_when_none_match(
    phase_repo: tuple[Path, str],
) -> None:
    root, base = phase_repo
    head = _commit(root, {"src/app.py": "x\n", "config/sub/app.toml": "x\n"})
    assert SECTION not in _brief(root, base, head)


def test_review_brief_cli_lists_changed_protected_paths(
    phase_repo: tuple[Path, str],
) -> None:
    root, base = phase_repo
    head = _commit(root, {".claude/hooks/gate.sh": "x\n", "src/app.py": "x\n"})
    result = invoke(
        "orchestra",
        ["review-brief", "--phase", "stripe", "--base", base, "--phase-head", head],
        root,
    )
    assert result.code == 0, result.err
    assert SECTION in result.out
    assert "- .claude/hooks/gate.sh" in result.out.split(SECTION, 1)[1]
    assert "judgment" in result.out


def test_review_brief_cli_omits_section_when_none_match(
    phase_repo: tuple[Path, str],
) -> None:
    root, base = phase_repo
    head = _commit(root, {"src/app.py": "x\n"})
    result = invoke(
        "orchestra",
        ["review-brief", "--phase", "stripe", "--base", base, "--phase-head", head],
        root,
    )
    assert result.code == 0, result.err
    assert SECTION not in result.out

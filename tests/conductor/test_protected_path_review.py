from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import make_project, seed_effort

from orchestra.canon.project import open_store
from orchestra.conductor.verification.review.review_brief import build_review_brief
from orchestra.config.project_config import ProjectConfigError
from orchestra.tools import Git
from tests.interfaces.interfaces_support import invoke

SECTION = "## Trust-surface edits"
POLICY = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[verification.trust_surface]
paths = [
  "pyproject.toml",
  ".semgrep/**",
  "config/*.toml",
  ".tuner/baselines/**",
  ".tuner/allowed_signers",
  "Makefile",
]
"""


@pytest.fixture
def phase_repo(tmp_path: Path) -> tuple[Path, str]:
    project = make_project(tmp_path)
    seed_effort(project, "payments", "stripe")
    (tmp_path / ".git" / "info" / "exclude").write_text(".canon/\n")
    (tmp_path / "orchestra.toml").write_text(POLICY, encoding="utf-8")
    git = Git(tmp_path)
    git.text("branch", "-M", "main")
    git.text("add", "orchestra.toml")
    git.text("commit", "-qm", "Seed trust surface policy")
    base = git.head()
    git.text("switch", "-c", "phase")
    return tmp_path, base


def _commit(root: Path, files: dict[str, str]) -> str:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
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
        architecture_context=lambda _records, _paths: ("", frozenset[str]()),
    )


def test_brief_lists_changed_trust_surface_paths(phase_repo: tuple[Path, str]) -> None:
    root, base = phase_repo
    head = _commit(
        root,
        {
            ".semgrep/rule.yml": "x\n",
            ".semgrep/nested/deep.yml": "x\n",
            "config/app.toml": "x\n",
            "config/sub/app.toml": "x\n",
            ".tuner/allowed_signers": "k\n",
            "src/app.py": "x\n",
        },
    )
    brief = _brief(root, base, head)
    assert SECTION in brief
    section = brief.split(SECTION, 1)[1]
    for listed in (
        ".semgrep/nested/deep.yml",
        ".semgrep/rule.yml",
        ".tuner/allowed_signers",
        "config/app.toml",
    ):
        assert f"- {listed}" in section
    assert "config/sub/app.toml" not in section
    assert "src/app.py" not in section
    assert "Do **not** emit a `judgment` blocker" in section


def test_brief_omits_trust_surface_section_when_none_match(
    phase_repo: tuple[Path, str],
) -> None:
    root, base = phase_repo
    head = _commit(root, {"src/app.py": "x\n", "config/sub/app.toml": "x\n"})
    assert SECTION not in _brief(root, base, head)


def test_review_brief_cli_lists_trust_surface_edits(phase_repo: tuple[Path, str]) -> None:
    root, base = phase_repo
    head = _commit(root, {".tuner/baselines/scan.json": "{}\n", "src/app.py": "x\n"})
    result = invoke(
        "orchestra",
        ["review-brief", "--phase", "stripe", "--base", base, "--phase-head", head],
        root,
    )
    assert result.code == 0, result.err
    assert SECTION in result.out
    assert "- .tuner/baselines/scan.json" in result.out


def test_review_brief_cli_omits_section_when_none_match(phase_repo: tuple[Path, str]) -> None:
    root, base = phase_repo
    head = _commit(root, {"src/app.py": "x\n"})
    result = invoke(
        "orchestra",
        ["review-brief", "--phase", "stripe", "--base", base, "--phase-head", head],
        root,
    )
    assert result.code == 0, result.err
    assert SECTION not in result.out


def test_head_removing_trust_surface_patterns_still_uses_base_patterns(
    phase_repo: tuple[Path, str],
) -> None:
    root, base = phase_repo
    head = _commit(
        root,
        {
            "orchestra.toml": '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n',
            ".semgrep/rule.yml": "x\n",
        },
    )
    section = _brief(root, base, head).split(SECTION, 1)[1]
    assert "- .semgrep/rule.yml" in section
    assert "- orchestra.toml" in section


def test_orchestra_toml_is_flagged_even_when_omitted_from_trust_surface_config(
    phase_repo: tuple[Path, str],
) -> None:
    root, _ = phase_repo
    base = _commit(
        root,
        {
            "orchestra.toml": '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n'
        },
    )
    head = _commit(
        root,
        {
            "orchestra.toml": (
                '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n'
                '[checks.x]\nkind = "static"\ncommand = "true"\n'
            )
        },
    )
    section = _brief(root, base, head).split(SECTION, 1)[1]
    assert "- orchestra.toml" in section


def test_failed_diff_raises_for_unknown_base(phase_repo: tuple[Path, str]) -> None:
    root, _ = phase_repo
    head = _commit(root, {".semgrep/rule.yml": "x\n"})
    with pytest.raises(RuntimeError):
        _brief(root, "0" * 40, head)


def test_failed_diff_raises_for_unknown_head(phase_repo: tuple[Path, str]) -> None:
    root, base = phase_repo
    _commit(root, {".semgrep/rule.yml": "x\n"})
    with pytest.raises(RuntimeError):
        _brief(root, base, "1" * 40)


def test_rename_out_of_trust_surface_is_still_flagged(phase_repo: tuple[Path, str]) -> None:
    root, _ = phase_repo
    base = _commit(root, {"config/app.toml": "same content\n" * 20})
    git = Git(root)
    git.text("mv", "config/app.toml", "src_app.toml")
    git.text("commit", "-qm", "Rename out")
    section = _brief(root, base, git.head()).split(SECTION, 1)[1]
    assert "- config/app.toml" in section


def test_brief_lists_nul_separated_names_with_non_ascii_and_space(
    phase_repo: tuple[Path, str],
) -> None:
    root, base = phase_repo
    head = _commit(root, {".semgrep/rülé.yml": "x\n", "config/my app.toml": "x\n"})
    section = _brief(root, base, head).split(SECTION, 1)[1]
    assert "- .semgrep/rülé.yml" in section
    assert "- config/my app.toml" in section


def test_missing_orchestra_toml_at_base_raises_project_config_error(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    seed_effort(project, "payments", "stripe")
    (tmp_path / ".git" / "info" / "exclude").write_text(".canon/\n")
    git = Git(tmp_path)
    git.text("branch", "-M", "main")
    git.text("rm", "-f", "--ignore-unmatch", "orchestra.toml")
    (tmp_path / "orchestra.toml").unlink(missing_ok=True)
    base = _commit(tmp_path, {"README.md": "init\n"})
    head = _commit(tmp_path, {"src/app.py": "x\n"})
    with pytest.raises(ProjectConfigError, match=r"orchestra\.toml"):
        _brief(tmp_path, base, head)

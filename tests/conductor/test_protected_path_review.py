from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import make_project, seed_effort
from interfaces.interfaces_support import invoke

from orchestra.canon.project import open_store
from orchestra.conductor.phases.workflow import workflow_review
from orchestra.conductor.verification.review.review_brief import build_review_brief
from orchestra.tools import Git

SECTION = "## Protected paths changed"
EXPECTED = "Expected (declared)"
NEEDS_HUMAN = "Needs human (undeclared)"
LIST_PATH = ".claude/gate-protected-paths.txt"
IGNORED = "### Ignored declarations"
MATCHER_PATH = "orchestra/conductor/verification/review/path_match.py"
GUARD_PATHS = (
    LIST_PATH,
    ".claude/hooks/gate_file_guard.py",
    ".claude/settings.json",
    MATCHER_PATH,
)
PROTECTED_LIST = (
    "# protected\n.claude/hooks/**\nconfig/*.toml\ntests/golden/**\n"
    f".claude/settings.json\n{MATCHER_PATH}\n.githooks/pre-commit\nMakefile\n"
)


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


def _declare(project_root: Path, *paths: str) -> None:
    project = open_store(project_root)
    phase = project.resolve("score:phase", "stripe")
    body = (
        f"{str(phase.get('body', '')).rstrip()}\n\n## Protected paths\n\n" + "\n".join(paths) + "\n"
    )
    project.update(phase["id"], body=body)


def _approve(project_root: Path) -> None:
    project = open_store(project_root)
    phase = project.resolve("score:phase", "stripe")
    body = str(phase.get("body", ""))
    if "## Requirements" not in body:
        body = f"## Requirements\n\nR1: Preserve the contract.\n\n{body}"
    project.update(phase["id"], record_type="score:phase", payload={"weight": "light"}, body=body)
    reviews = []
    for step in ("spec", "design"):
        reviews.append(
            workflow_review.record_step_review(
                project,
                phase="stripe",
                step=step,
                artifact=project.resolve("score:phase", "stripe"),
                authority="user-approval",
                basis="Approved in the test fixture.",
                source_reviews=list(reviews),
            )
        )


def _split(brief: str) -> tuple[str, str]:
    assert SECTION in brief
    section = brief.split(SECTION, 1)[1]
    assert EXPECTED in section
    assert NEEDS_HUMAN in section
    expected, needs_human = section.split(NEEDS_HUMAN, 1)
    return expected.split(EXPECTED, 1)[1], needs_human


def _brief(project_root: Path, base: str, head: str) -> str:
    project = open_store(project_root)
    return build_review_brief(
        project,
        project_root,
        base=base,
        phase_head=head,
        phase="stripe",
        architecture_review=lambda *_: "",
        architecture_context=lambda _records, _paths: ("", frozenset[str]()),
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
    expected, needs_human = _split(brief)
    assert "- .claude/hooks/gate.sh" in needs_human
    assert "- config/app.toml" in needs_human
    assert "judgment" in needs_human
    assert "needs: human" in needs_human
    assert "- " not in expected.replace("(none)", "")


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
    assert NEEDS_HUMAN in result.out
    assert "- .claude/hooks/gate.sh" in result.out.split(NEEDS_HUMAN, 1)[1]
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


def test_declared_path_is_expected_and_undeclared_needs_human(
    phase_repo: tuple[Path, str],
) -> None:
    root, base = phase_repo
    _declare(root, ".claude/hooks/gate.sh")
    _approve(root)
    head = _commit(root, {".claude/hooks/gate.sh": "x\n", "config/app.toml": "x\n"})
    expected, needs_human = _split(_brief(root, base, head))
    assert "- .claude/hooks/gate.sh" in expected
    assert ".claude/hooks/gate.sh" not in needs_human
    assert "- config/app.toml" in needs_human
    assert "config/app.toml" not in expected
    assert "judgment" in needs_human


def test_declared_path_is_expected_by_glob(phase_repo: tuple[Path, str]) -> None:
    root, base = phase_repo
    _declare(root, ".claude/hooks/**")
    _approve(root)
    head = _commit(root, {".claude/hooks/nested/deep.sh": "x\n"})
    expected, needs_human = _split(_brief(root, base, head))
    assert "- .claude/hooks/nested/deep.sh" in expected
    assert ".claude/hooks/nested/deep.sh" not in needs_human


def test_declared_path_is_expected_leaves_no_instruction_when_all_declared(
    phase_repo: tuple[Path, str],
) -> None:
    root, base = phase_repo
    _declare(root, "config/app.toml")
    _approve(root)
    head = _commit(root, {"config/app.toml": "x\n"})
    expected, needs_human = _split(_brief(root, base, head))
    assert "- config/app.toml" in expected
    assert "needs: human" not in needs_human
    assert "- config/app.toml" not in needs_human


def test_list_deleted_in_phase_still_lists_edited_protected_file(
    phase_repo: tuple[Path, str],
) -> None:
    root, base = phase_repo
    (root / LIST_PATH).unlink()
    (root / ".claude" / "hooks").mkdir()
    (root / ".claude" / "hooks" / "gate.sh").write_text("x\n")
    git = Git(root)
    git.text("add", "-A", ".claude")
    git.text("commit", "-qm", "Delete list and edit hook")
    _, needs_human = _split(_brief(root, base, git.head()))
    assert "- .claude/hooks/gate.sh" in needs_human
    assert f"- {LIST_PATH}" in needs_human


def test_list_deleted_in_phase_trimmed_variant_still_lists_edited_protected_file(
    phase_repo: tuple[Path, str],
) -> None:
    root, base = phase_repo
    head = _commit(
        root,
        {LIST_PATH: "# protected\nconfig/*.toml\n", ".claude/hooks/gate.sh": "x\n"},
    )
    _, needs_human = _split(_brief(root, base, head))
    assert "- .claude/hooks/gate.sh" in needs_human
    assert f"- {LIST_PATH}" in needs_human


def test_list_unchanged_in_phase_is_not_flagged(phase_repo: tuple[Path, str]) -> None:
    root, base = phase_repo
    head = _commit(root, {".claude/hooks/gate.sh": "x\n"})
    assert f"- {LIST_PATH}" not in _brief(root, base, head)


def test_failed_diff_raises_for_unknown_base(phase_repo: tuple[Path, str]) -> None:
    root, _ = phase_repo
    head = _commit(root, {".claude/hooks/gate.sh": "x\n"})
    with pytest.raises(RuntimeError):
        _brief(root, "0" * 40, head)


def test_failed_diff_raises_for_unknown_head(phase_repo: tuple[Path, str]) -> None:
    root, base = phase_repo
    _commit(root, {".claude/hooks/gate.sh": "x\n"})
    with pytest.raises(RuntimeError):
        _brief(root, base, "1" * 40)


def test_failed_diff_raises_lists_rename_out_of_protected_path(
    phase_repo: tuple[Path, str],
) -> None:
    root, _ = phase_repo
    base = _commit(root, {"config/app.toml": "same content\n" * 20})
    git = Git(root)
    git.text("mv", "config/app.toml", "src_app.toml")
    git.text("commit", "-qm", "Rename out")
    _, needs_human = _split(_brief(root, base, git.head()))
    assert "- config/app.toml" in needs_human


def test_brief_lists_nul_separated_names_with_non_ascii_and_space(
    phase_repo: tuple[Path, str],
) -> None:
    root, _ = phase_repo
    base = _commit(root, {LIST_PATH: f"{PROTECTED_LIST}.semgrep/**\n"})
    head = _commit(root, {".semgrep/rülé.yml": "x\n", "config/my app.toml": "x\n"})
    section = _brief(root, base, head).split(SECTION, 1)[1]
    assert "- .semgrep/rülé.yml" in section
    assert "- config/my app.toml" in section


@pytest.mark.parametrize("guard_path", GUARD_PATHS)
def test_guard_files_never_declarable(phase_repo: tuple[Path, str], guard_path: str) -> None:
    root, base = phase_repo
    _declare(root, guard_path)
    head = _commit(root, {guard_path: "changed\n"})
    expected, needs_human = _split(_brief(root, base, head))
    assert f"- {guard_path}" in needs_human
    assert guard_path not in expected
    assert "judgment" in needs_human
    assert "needs: human" in needs_human


@pytest.mark.parametrize("declaration", ["**", "*", ".claude/**", "tests/**"])
def test_broad_declaration_ignored(phase_repo: tuple[Path, str], declaration: str) -> None:
    root, base = phase_repo
    _declare(root, declaration)
    head = _commit(
        root,
        {
            ".claude/hooks/gate.sh": "x\n",
            "config/app.toml": "x\n",
            "tests/golden/a.txt": "x\n",
        },
    )
    brief = _brief(root, base, head)
    expected, needs_human = _split(brief)
    for path in (".claude/hooks/gate.sh", "config/app.toml", "tests/golden/a.txt"):
        assert f"- {path}" in needs_human
    assert "- " not in expected.replace("(none)", "")
    assert IGNORED in brief
    assert declaration in brief.split(IGNORED, 1)[1]


def test_broad_declaration_ignored_names_each_ignored_declaration(
    phase_repo: tuple[Path, str],
) -> None:
    root, base = phase_repo
    _declare(root, "**", "*", ".claude/**", "tests/**")
    head = _commit(root, {"config/app.toml": "x\n"})
    brief = _brief(root, base, head)
    assert IGNORED in brief
    ignored = brief.split(IGNORED, 1)[1]
    for declaration in ("**", "*", ".claude/**", "tests/**"):
        assert f"- `{declaration}`" in ignored


def test_broad_declaration_ignored_keeps_narrow_declaration_expected(
    phase_repo: tuple[Path, str],
) -> None:
    root, base = phase_repo
    _declare(root, "**", "config/app.toml")
    _approve(root)
    head = _commit(root, {"config/app.toml": "x\n", ".claude/hooks/gate.sh": "x\n"})
    expected, needs_human = _split(_brief(root, base, head))
    assert "- config/app.toml" in expected
    assert "- .claude/hooks/gate.sh" in needs_human
    assert "config/app.toml" not in needs_human


def test_broad_declaration_ignored_omits_part_when_all_declarations_are_narrow(
    phase_repo: tuple[Path, str],
) -> None:
    root, base = phase_repo
    _declare(root, "config/app.toml")
    head = _commit(root, {"config/app.toml": "x\n"})
    assert IGNORED not in _brief(root, base, head)


@pytest.mark.parametrize(
    "declaration", [".claude/**/*", "tests/**/*", "tests/*/**", "tests/*/*", "**/*"]
)
def test_equivalent_whole_directory_declaration_ignored(
    phase_repo: tuple[Path, str], declaration: str
) -> None:
    root, base = phase_repo
    _declare(root, declaration)
    head = _commit(root, {".claude/hooks/gate.sh": "x\n", "tests/golden/a.txt": "x\n"})
    brief = _brief(root, base, head)
    expected, needs_human = _split(brief)
    for path in (".claude/hooks/gate.sh", "tests/golden/a.txt"):
        assert f"- {path}" in needs_human
    assert "- " not in expected.replace("(none)", "")
    assert IGNORED in brief
    assert f"- `{declaration}`" in brief.split(IGNORED, 1)[1]


def test_single_segment_declaration_stays_narrow(phase_repo: tuple[Path, str]) -> None:
    root, base = phase_repo
    _declare(root, "Makefile")
    _approve(root)
    head = _commit(root, {"Makefile": "x\n", "config/app.toml": "x\n"})
    expected, needs_human = _split(_brief(root, base, head))
    assert "- Makefile" in expected
    assert "- config/app.toml" in needs_human


def test_guard_owned_expected_only_when_approved(phase_repo: tuple[Path, str]) -> None:
    root, base = phase_repo
    _declare(root, ".githooks/pre-commit", LIST_PATH)
    head = _commit(root, {".githooks/pre-commit": "x\n", LIST_PATH: f"{PROTECTED_LIST}# edit\n"})
    _, needs_human = _split(_brief(root, base, head))
    assert "- .githooks/pre-commit" in needs_human
    _approve(root)
    expected, needs_human = _split(_brief(root, base, head))
    assert "- .githooks/pre-commit" in expected
    assert ".githooks/pre-commit" not in needs_human
    assert f"- {LIST_PATH}" in needs_human
    assert LIST_PATH not in expected


def test_declared_non_guard_owned_path_needs_human_without_approval(
    phase_repo: tuple[Path, str],
) -> None:
    root, base = phase_repo
    _declare(root, "config/app.toml")
    head = _commit(root, {"config/app.toml": "x\n"})
    expected, needs_human = _split(_brief(root, base, head))
    assert "- config/app.toml" in needs_human
    assert "config/app.toml" not in expected

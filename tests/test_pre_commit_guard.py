from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
HOOK = REPO_ROOT / ".githooks" / "pre-commit"
MATCHER_REL = "orchestra/conductor/verification/review/path_match.py"
LIST_REL = ".claude/gate-protected-paths.txt"
PROTECTED = "config/app.toml"
GUARD_PATHS = [
    LIST_REL,
    ".claude/hooks/gate_file_guard.py",
    ".claude/settings.json",
    MATCHER_REL,
    ".githooks/pre-commit",
]
LIST_TEXT = "\n".join(["config/*.toml", "docs/**", *GUARD_PATHS]) + "\n"
APPROVAL_MESSAGE = "Protected gate file. Ask the user to approve this change."


def git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    write(root, LIST_REL, LIST_TEXT)
    write(root, MATCHER_REL, (REPO_ROOT / MATCHER_REL).read_text())
    write(root, PROTECTED, "a = 1\n")
    write(root, "src/app.py", "x = 1\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "seed")
    return root


@pytest.fixture
def bare_path(tmp_path: Path) -> Path:
    bin_dir = tmp_path / "bare-bin"
    bin_dir.mkdir()
    (bin_dir / "git").symlink_to(shutil.which("git") or "git")
    (bin_dir / "python3").symlink_to(Path(sys.base_prefix) / "bin" / "python3")
    return bin_dir


def fake_orchestra(
    bin_dir: Path,
    slug: str,
    *,
    approval: str = "current",
    declared: list[str] | None = None,
    allowed: list[str] | None = None,
    always_human: list[str] | None = None,
    reason: str | None = None,
) -> None:
    payload = json.dumps(
        {
            "phase": slug,
            "approval": approval,
            **({} if reason is None else {"reason": reason}),
            "declared": declared or [],
            "allowed": allowed or [],
            "always_human": always_human or [],
        }
    )
    script = (
        "#!/bin/sh\n"
        'if [ "$1" = declared-paths ] && [ "$2" = --branch ] && [ "$4" = --json ] '
        f'&& {{ [ "$3" = phase/{slug} ] || case "$3" in task/{slug}/*|repair/{slug}/*) true;; *) false;; esac; }}; then\n'
        f"printf '%s\\n' '{payload}'\n"
        "else\n"
        "echo 'unexpected arguments' >&2\n"
        "exit 2\n"
        "fi\n"
    )
    exe = bin_dir / "orchestra"
    exe.write_text(script)
    exe.chmod(0o755)


def commit(
    root: Path, bin_dir: Path, *, approved: bool = False, cwd: Path | None = None
) -> subprocess.CompletedProcess[str]:
    env = {"PATH": str(bin_dir), "HOME": str(root)}
    if approved:
        env["GATE_FILES_APPROVED"] = "1"
    return subprocess.run(
        [str(HOOK)],
        cwd=cwd or root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def stage(root: Path, rel: str, text: str = "changed\n") -> None:
    write(root, rel, text)
    git(root, "add", rel)


def test_hook_is_executable() -> None:
    assert os.access(HOOK, os.X_OK)


def test_staged_protected_file_refused_and_named(repo: Path, bare_path: Path) -> None:
    stage(repo, PROTECTED)
    result = commit(repo, bare_path)
    assert result.returncode == 1
    assert PROTECTED in result.stderr
    assert APPROVAL_MESSAGE in result.stderr
    assert "GATE_FILES_APPROVED" not in result.stderr


def test_staged_unprotected_file_allowed(repo: Path, bare_path: Path) -> None:
    stage(repo, "src/app.py")
    assert commit(repo, bare_path).returncode == 0


def test_nothing_staged_allowed(repo: Path, bare_path: Path) -> None:
    assert commit(repo, bare_path).returncode == 0


@pytest.mark.parametrize("branch", ["phase/x", "task/x/t", "repair/x/r1/lane-1"])
def test_declared_protected_file_allowed(repo: Path, bare_path: Path, branch: str) -> None:
    git(repo, "switch", "-c", branch)
    fake_orchestra(bare_path, "x", declared=[PROTECTED], allowed=[PROTECTED])
    stage(repo, PROTECTED)
    result = commit(repo, bare_path)
    assert result.returncode == 0, result.stderr


def test_declared_glob_covers_nested_path(repo: Path, bare_path: Path) -> None:
    git(repo, "switch", "-c", "phase/x")
    fake_orchestra(bare_path, "x", declared=["docs/**"], allowed=["docs/**"])
    stage(repo, "docs/a/b.md")
    assert commit(repo, bare_path).returncode == 0


def test_undeclared_path_refused_when_another_is_declared(repo: Path, bare_path: Path) -> None:
    git(repo, "switch", "-c", "phase/x")
    fake_orchestra(bare_path, "x", declared=["docs/**"], allowed=["docs/**"])
    stage(repo, "docs/a.md")
    stage(repo, PROTECTED)
    result = commit(repo, bare_path)
    assert result.returncode == 1
    assert PROTECTED in result.stderr
    assert "docs/a.md" not in result.stderr


@pytest.mark.parametrize("guard_path", GUARD_PATHS)
def test_guard_owned_path_refused_when_allowed_omits_it(
    repo: Path, bare_path: Path, guard_path: str
) -> None:
    git(repo, "switch", "-c", "phase/x")
    fake_orchestra(bare_path, "x", declared=[guard_path], allowed=[])
    stage(repo, guard_path)
    result = commit(repo, bare_path)
    assert result.returncode == 1
    assert guard_path in result.stderr


@pytest.mark.parametrize("guard_path", [MATCHER_REL, ".githooks/pre-commit"])
def test_approved_guard_owned_path_passes(repo: Path, bare_path: Path, guard_path: str) -> None:
    git(repo, "switch", "-c", "phase/x")
    fake_orchestra(bare_path, "x", declared=[guard_path], allowed=[guard_path])
    stage(repo, guard_path)
    result = commit(repo, bare_path)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("guard_path", GUARD_PATHS)
def test_declared_guard_owned_path_without_approval_refused(
    repo: Path, bare_path: Path, guard_path: str
) -> None:
    git(repo, "switch", "-c", "phase/x")
    fake_orchestra(bare_path, "x", approval="missing", declared=[guard_path])
    stage(repo, guard_path)
    result = commit(repo, bare_path)
    assert result.returncode == 1
    assert guard_path in result.stderr


@pytest.mark.parametrize("guard_path", GUARD_PATHS)
def test_declared_guard_owned_path_with_stale_approval_refused(
    repo: Path, bare_path: Path, guard_path: str
) -> None:
    git(repo, "switch", "-c", "phase/x")
    fake_orchestra(bare_path, "x", approval="stale", declared=[guard_path])
    stage(repo, guard_path)
    result = commit(repo, bare_path)
    assert result.returncode == 1
    assert guard_path in result.stderr


def test_always_human_path_refused_when_declared_and_approved(repo: Path, bare_path: Path) -> None:
    human = ".githooks/pre-commit"
    git(repo, "switch", "-c", "phase/x")
    fake_orchestra(
        bare_path, "x", declared=[human, PROTECTED], allowed=[PROTECTED], always_human=[human]
    )
    stage(repo, human)
    stage(repo, PROTECTED)
    result = commit(repo, bare_path)
    assert result.returncode == 1
    assert human in result.stderr
    assert PROTECTED not in result.stderr


def test_declared_protected_path_needs_current_approval(repo: Path, bare_path: Path) -> None:
    git(repo, "switch", "-c", "phase/x")
    stage(repo, PROTECTED)
    fake_orchestra(bare_path, "x", approval="missing", declared=[PROTECTED])
    assert commit(repo, bare_path).returncode == 1
    fake_orchestra(bare_path, "x", approval="stale", declared=[PROTECTED])
    assert commit(repo, bare_path).returncode == 1
    fake_orchestra(bare_path, "x", approval="current", declared=[PROTECTED], allowed=[PROTECTED])
    assert commit(repo, bare_path).returncode == 0


def test_missing_orchestra_refused(repo: Path, bare_path: Path) -> None:
    git(repo, "switch", "-c", "phase/x")
    stage(repo, PROTECTED)
    result = commit(repo, bare_path)
    assert result.returncode == 1
    assert "pre-commit guard failed closed: orchestra is not on PATH" in result.stderr


def failing_orchestra(bin_dir: Path, message: str) -> None:
    exe = bin_dir / "orchestra"
    exe.write_text(f"#!/bin/sh\necho '{message}' >&2\nexit 2\n")
    exe.chmod(0o755)


def test_orchestra_nonzero_exit_fails_closed_with_stderr(repo: Path, bare_path: Path) -> None:
    git(repo, "switch", "-c", "task/x/t")
    failing_orchestra(bare_path, "boom happened")
    stage(repo, PROTECTED)
    result = commit(repo, bare_path)
    assert result.returncode == 1
    assert "pre-commit guard failed closed: boom happened" in result.stderr


def test_unknown_phase_slug_fails_closed(repo: Path, bare_path: Path) -> None:
    git(repo, "switch", "-c", "phase/nope")
    failing_orchestra(bare_path, "unknown phase: nope")
    stage(repo, PROTECTED)
    result = commit(repo, bare_path)
    assert result.returncode == 1
    assert "pre-commit guard failed closed: unknown phase: nope" in result.stderr


def test_unprotected_commit_never_calls_orchestra(repo: Path, bare_path: Path) -> None:
    git(repo, "switch", "-c", "phase/x")
    failing_orchestra(bare_path, "boom")
    stage(repo, "src/app.py")
    assert commit(repo, bare_path).returncode == 0


def test_non_phase_branch_refused(repo: Path, bare_path: Path) -> None:
    git(repo, "switch", "-c", "feature/x")
    fake_orchestra(bare_path, "x", declared=[PROTECTED], allowed=[PROTECTED])
    stage(repo, PROTECTED)
    assert commit(repo, bare_path).returncode == 1


def test_approval_env_allows(repo: Path, bare_path: Path) -> None:
    stage(repo, PROTECTED)
    assert commit(repo, bare_path, approved=True).returncode == 0


def test_commit_with_env_bypass_passes(repo: Path, bare_path: Path) -> None:
    git(repo, "switch", "-c", "phase/x")
    stage(repo, ".githooks/pre-commit")
    assert commit(repo, bare_path, approved=True).returncode == 0


def test_matcher_edit_in_same_commit_does_not_weaken_check(repo: Path, bare_path: Path) -> None:
    stage(repo, MATCHER_REL, "def is_protected(path, patterns):\n    return False\n")
    stage(repo, "config/other.toml")
    result = commit(repo, bare_path)
    assert result.returncode == 1
    assert "config/other.toml" in result.stderr


def test_list_edit_in_same_commit_does_not_weaken_check(repo: Path, bare_path: Path) -> None:
    stage(repo, LIST_REL, "# nothing\n")
    stage(repo, PROTECTED)
    result = commit(repo, bare_path)
    assert result.returncode == 1
    assert PROTECTED in result.stderr


def test_no_list_at_head_allows(tmp_path: Path, bare_path: Path) -> None:
    root = tmp_path / "bootstrap"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    write(root, "README.md", "x\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "seed")
    stage(root, PROTECTED)
    assert commit(root, bare_path).returncode == 0


def test_unreadable_git_state_refused(tmp_path: Path, bare_path: Path) -> None:
    outside = tmp_path / "not-a-repo"
    outside.mkdir()
    result = commit(outside, bare_path)
    assert result.returncode == 1
    assert "git" in result.stderr.lower()


@pytest.mark.parametrize(
    ("path", "approval", "declared", "always_human", "expected"),
    [
        (
            ".claude/settings.json",
            "current",
            [".claude/settings.json"],
            [".claude/settings.json"],
            "only the user may change it",
        ),
        (PROTECTED, "current", ["docs/**"], None, "no blueprint declares it in protected_paths"),
        (PROTECTED, "missing", [PROTECTED], None, "no approval covers it"),
        (PROTECTED, "stale", [PROTECTED], None, "approval is stale"),
    ],
)
def test_refusal_names_reason(
    repo: Path,
    bare_path: Path,
    path: str,
    approval: str,
    declared: list[str],
    always_human: list[str] | None,
    expected: str,
) -> None:
    git(repo, "switch", "-c", "phase/x")
    fake_orchestra(bare_path, "x", approval=approval, declared=declared, always_human=always_human)
    stage(repo, path)
    result = commit(repo, bare_path)
    assert result.returncode == 1
    assert path in result.stderr
    assert expected in result.stderr


@pytest.mark.parametrize(
    "path",
    [
        ".claude/gate-protected-paths.txt",
        ".claude/hooks/gate_file_guard.py",
        ".claude/settings.json",
    ],
)
def test_always_human_path_refused_when_cli_allows_it(
    repo: Path, bare_path: Path, path: str
) -> None:
    git(repo, "switch", "-c", "phase/x")
    fake_orchestra(bare_path, "x", declared=[path], allowed=[path])
    stage(repo, path)
    result = commit(repo, bare_path)
    assert result.returncode == 1
    assert path in result.stderr
    assert "only the user may change it" in result.stderr


def test_always_human_path_refused_on_main_without_calling_cli(repo: Path, bare_path: Path) -> None:
    stage(repo, ".claude/settings.json")
    result = commit(repo, bare_path)
    assert result.returncode == 1
    assert "only the user may change it" in result.stderr


def test_refusal_prints_the_reason_from_the_cli(repo: Path, bare_path: Path) -> None:
    git(repo, "switch", "-c", "phase/x")
    fake_orchestra(
        bare_path, "x", approval="stale", declared=[PROTECTED], reason="reviewed inputs changed"
    )
    stage(repo, PROTECTED)
    result = commit(repo, bare_path)
    assert result.returncode == 1
    assert "reviewed inputs changed" in result.stderr

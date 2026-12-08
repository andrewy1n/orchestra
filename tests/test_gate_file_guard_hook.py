from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCE_HOOK = REPO_ROOT / ".claude" / "hooks" / "gate_file_guard.py"
HOOK = SOURCE_HOOK
LIST_FILE = REPO_ROOT / ".claude" / "gate-protected-paths.txt"

PROTECTED = "tests/foreign_payload_allowlist.txt"


MATCHER_REL = "orchestra/conductor/verification/review/path_match.py"
INSTALL_MESSAGE = (
    "The gate-file pre-commit hook is not installed. "
    "Ask the user to run once: git config core.hooksPath .githooks, then retry."
)


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=True)


def build_repo(root: Path, hooks_path: str | None) -> Path:
    root.mkdir(parents=True)
    git(root, "init", "-q")
    if hooks_path is not None:
        git(root, "config", "core.hooksPath", hooks_path)
    for rel in (
        ".claude/hooks/gate_file_guard.py",
        ".claude/gate-protected-paths.txt",
        MATCHER_REL,
        ".githooks/pre-commit",
    ):
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text((REPO_ROOT / rel).read_text())
    return root / ".claude" / "hooks" / "gate_file_guard.py"


@pytest.fixture(autouse=True)
def installed_repo(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    hook = build_repo(tmp_path_factory.mktemp("installed") / "repo", ".githooks")
    monkeypatch.setattr(sys.modules[__name__], "HOOK", hook)
    monkeypatch.setattr(sys.modules[__name__], "REPO_ROOT", hook.parents[2])
    return hook


def run_hook(
    payload: dict[str, object], env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(payload),
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def run_raw(stdin: str, hook: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(hook or HOOK)],
        input=stdin,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def decision(payload: dict[str, object]) -> dict[str, str] | None:
    result = run_hook(payload)
    assert result.returncode == 0, result.stderr
    if not result.stdout.strip():
        return None
    return json.loads(result.stdout)["hookSpecificOutput"]


def file_tool(tool: str, path: str) -> dict[str, object]:
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    return {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {key: path}}


def is_denied(payload: dict[str, object]) -> bool:
    out = decision(payload)
    return out is not None and out["permissionDecision"] == "deny"


@pytest.mark.parametrize("tool", ["Edit", "Write", "MultiEdit", "NotebookEdit"])
@pytest.mark.parametrize(
    "path",
    [
        PROTECTED,
        ".semgrep/blocking/processes.yml",
        "tests/test_lint_config_guard.py",
        "tests/test_semgrep_rules.py",
        ".claude/settings.json",
    ],
)
def test_edit_write_refused(tool: str, path: str) -> None:
    assert is_denied(file_tool(tool, path))


def test_edit_write_refused_for_absolute_path() -> None:
    assert is_denied(file_tool("Edit", str(REPO_ROOT / PROTECTED)))


def test_edit_write_unprotected_path_allowed() -> None:
    assert decision(file_tool("Edit", "orchestra/cli.py")) is None


def test_refusal_names_path() -> None:
    out = decision(file_tool("Write", PROTECTED))
    assert out is not None
    assert out["hookEventName"] == "PreToolUse"
    assert PROTECTED in out["permissionDecisionReason"]


def test_refusal_asks_user() -> None:
    out = decision(file_tool("Write", PROTECTED))
    assert out is not None
    assert "ask the user" in out["permissionDecisionReason"].lower()


@pytest.mark.parametrize(
    ("read", "write"),
    [
        (file_tool("Read", PROTECTED), file_tool("Write", PROTECTED)),
        (
            {
                "hook_event_name": "PreToolUse",
                "tool_name": "Grep",
                "tool_input": {"pattern": "x", "path": PROTECTED},
            },
            file_tool("Edit", PROTECTED),
        ),
    ],
)
def test_reads_allowed(read: dict[str, object], write: dict[str, object]) -> None:
    assert decision(read) is None
    assert is_denied(write)


def test_single_list_file() -> None:
    assert LIST_FILE.is_file()
    lists = sorted(p.name for p in (REPO_ROOT / ".claude").glob("*protected*"))
    assert lists == [LIST_FILE.name]


def test_single_list_file_seeds_protected_paths() -> None:
    patterns = {
        line.strip()
        for line in LIST_FILE.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    assert {
        ".semgrep/**",
        PROTECTED,
        "tests/test_subprocess_rule.py",
        "tests/test_*_guard.py",
        "tests/test_semgrep_rules.py",
    } <= patterns


@pytest.mark.parametrize("tool", ["Edit", "Write"])
def test_list_file_protected(tool: str) -> None:
    assert is_denied(file_tool(tool, ".claude/gate-protected-paths.txt"))


def test_list_file_protected_hook_and_settings() -> None:
    assert is_denied(file_tool("Edit", ".claude/hooks/gate_file_guard.py"))
    assert is_denied(file_tool("Edit", ".claude/settings.json"))


def test_stdin_entry_point_fails_closed_on_empty_input() -> None:
    result = run_raw("")
    assert result.returncode == 0
    out = json.loads(result.stdout)["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny"
    assert "empty" in out["permissionDecisionReason"].lower()


def test_stdin_entry_point_emits_json_on_deny() -> None:
    result = run_hook(file_tool("Edit", PROTECTED))
    assert result.returncode == 0
    out = json.loads(result.stdout)["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny"


def denial_reason(result: subprocess.CompletedProcess[str]) -> str:
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny"
    return out["permissionDecisionReason"].lower()


@pytest.mark.parametrize(
    ("stdin", "named"),
    [
        ("{not json", "json"),
        ("[1, 2]", "object"),
        ('"text"', "object"),
    ],
)
def test_fails_closed_on_bad_input(stdin: str, named: str) -> None:
    assert named in denial_reason(run_raw(stdin))


@pytest.fixture
def sandbox_hook(tmp_path: Path) -> Path:
    hook = tmp_path / ".claude" / "hooks" / "gate_file_guard.py"
    matcher = tmp_path / "orchestra" / "conductor" / "verification" / "review" / "path_match.py"
    hook.parent.mkdir(parents=True)
    matcher.parent.mkdir(parents=True)
    hook.write_text(SOURCE_HOOK.read_text())
    matcher.write_text((SOURCE_HOOK.parents[2] / MATCHER_REL).read_text())
    (tmp_path / ".githooks").mkdir()
    (tmp_path / ".githooks" / "pre-commit").write_text("#!/bin/sh\n")
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "core.hooksPath", ".githooks")
    return hook


def test_fails_closed_on_missing_list_file(sandbox_hook: Path) -> None:
    reason = denial_reason(run_raw(json.dumps(file_tool("Edit", "x.py")), sandbox_hook))
    assert "gate-protected-paths.txt" in reason


def test_fails_closed_on_unreadable_list_file(sandbox_hook: Path) -> None:
    (sandbox_hook.parents[1] / "gate-protected-paths.txt").mkdir()
    reason = denial_reason(run_raw(json.dumps(file_tool("Edit", "x.py")), sandbox_hook))
    assert "gate-protected-paths.txt" in reason


MATCHER = "orchestra/conductor/verification/review/path_match.py"


@pytest.mark.parametrize("tool", ["Edit", "Write", "MultiEdit"])
def test_matcher_file_protected(tool: str) -> None:
    assert is_denied(file_tool(tool, MATCHER))


def test_notebook_path_checked() -> None:
    payload = {
        "tool_name": "NotebookEdit",
        "tool_input": {"notebook_path": PROTECTED},
    }
    assert is_denied(payload)


@pytest.mark.parametrize(
    "command",
    [
        "git -c core.hooksPath=/dev/null commit -m x",
        "git config core.hooksPath /dev/null",
        "GATE_FILES_APPROVED=1 git commit -m x",
        "export GATE_FILES_APPROVED=1",
        "git commit --no-verify -m x",
        "git commit -n -m x",
        "git commit -an -m x",
        "git commit -m x -n",
        "git push --no-verify",
        "git -c core.hookspath=/dev/null commit -m x",
        "git config CORE.HOOKSPATH /dev/null",
    ],
)
def test_bash_gate_bypass_denied(command: str) -> None:
    out = decision({"tool_name": "Bash", "tool_input": {"command": command}})
    assert out is not None
    assert out["permissionDecision"] == "deny"
    reason = out["permissionDecisionReason"]
    assert "gate-file check" in reason
    assert "user must approve" in reason
    assert "GATE_FILES_APPROVED" not in reason


@pytest.mark.parametrize(
    "command",
    [
        "ls",
        "git commit -m x",
        "git commit -m 'add new thing'",
        "git add .",
        "orchestra workflow status x",
        f"echo x > {PROTECTED}",
        "",
    ],
)
def test_ordinary_bash_allowed(command: str) -> None:
    assert decision({"tool_name": "Bash", "tool_input": {"command": command}}) is None


def hook_decision(hook: Path, payload: dict[str, object]) -> dict[str, str] | None:
    result = subprocess.run(
        [sys.executable, str(hook)],
        input=json.dumps(payload),
        cwd=hook.parents[2],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)["hookSpecificOutput"] if result.stdout.strip() else None


@pytest.mark.parametrize("hooks_path", [None, "other-hooks"])
@pytest.mark.parametrize("tool", ["Edit", "Write", "MultiEdit", "NotebookEdit"])
def test_uninstalled_hook_denies_file_tools(
    tmp_path: Path, hooks_path: str | None, tool: str
) -> None:
    hook = build_repo(tmp_path / "repo", hooks_path)
    out = hook_decision(hook, file_tool(tool, "orchestra/cli.py"))
    assert out is not None
    assert out["permissionDecision"] == "deny"
    assert out["permissionDecisionReason"] == INSTALL_MESSAGE


def test_installed_hook_allows_unprotected_path(tmp_path: Path) -> None:
    hook = build_repo(tmp_path / "repo", ".githooks")
    assert hook_decision(hook, file_tool("Edit", "orchestra/cli.py")) is None


def test_uninstalled_hook_does_not_affect_bash(tmp_path: Path) -> None:
    hook = build_repo(tmp_path / "repo", None)
    assert hook_decision(hook, {"tool_name": "Bash", "tool_input": {"command": "ls"}}) is None


def test_missing_pre_commit_file_fails_closed(sandbox_hook: Path) -> None:
    (sandbox_hook.parents[1] / "gate-protected-paths.txt").write_text("x.txt\n")
    (sandbox_hook.parents[2] / ".githooks" / "pre-commit").unlink()
    reason = denial_reason(run_raw(json.dumps(file_tool("Edit", "y.py")), sandbox_hook))
    assert ".githooks/pre-commit" in reason
    assert "missing" in reason


def test_uninstalled_check_fails_closed_without_git(tmp_path: Path) -> None:
    hook = build_repo(tmp_path / "repo", ".githooks")
    result = subprocess.run(
        [sys.executable, str(hook)],
        input=json.dumps(file_tool("Edit", "orchestra/cli.py")),
        cwd=hook.parents[2],
        env={"PATH": str(tmp_path / "empty")},
        capture_output=True,
        text=True,
        check=False,
    )
    out = json.loads(result.stdout)["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny"


ALWAYS_HUMAN = ".claude/settings.json"


def fake_orchestra(bin_dir: Path, branch: str, body: str, exit_code: int = 0) -> dict[str, str]:
    bin_dir.mkdir(exist_ok=True)
    exe = bin_dir / "orchestra"
    exe.write_text(
        "#!/bin/sh\n"
        f'if [ "$*" != "declared-paths --branch {branch} --json" ]; then exit 3; fi\n'
        f"cat <<'EOF'\n{body}\nEOF\n"
        f"exit {exit_code}\n"
    )
    exe.chmod(0o755)
    return {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}


def approval(approval_state: str, allowed: list[str]) -> str:
    return json.dumps(
        {
            "phase": "stripe",
            "approval": approval_state,
            "declared": allowed,
            "allowed": allowed,
            "always_human": [ALWAYS_HUMAN],
        }
    )


def switch_branch(branch: str) -> None:
    git(REPO_ROOT, "checkout", "-q", "-b", branch)


def decision_with(payload: dict[str, object], env: dict[str, str]) -> dict[str, str] | None:
    result = run_hook(payload, env)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)["hookSpecificOutput"] if result.stdout.strip() else None


def test_declared_approved_path_is_allowed(tmp_path: Path) -> None:
    switch_branch("phase/stripe")
    env = fake_orchestra(tmp_path / "bin", "phase/stripe", approval("current", [PROTECTED]))
    assert decision_with(file_tool("Edit", PROTECTED), env) is None


def test_declared_path_without_approval_is_denied(tmp_path: Path) -> None:
    switch_branch("phase/stripe")
    env = fake_orchestra(tmp_path / "bin", "phase/stripe", approval("missing", []))
    out = decision_with(file_tool("Edit", PROTECTED), env)
    assert out is not None
    assert out["permissionDecision"] == "deny"
    assert PROTECTED in out["permissionDecisionReason"]


def test_declared_approved_path_is_allowed_on_a_repair_branch(tmp_path: Path) -> None:
    branch = "repair/stripe/r1/lane-1"
    switch_branch(branch)
    env = fake_orchestra(tmp_path / "bin", branch, approval("current", [PROTECTED]))
    assert decision_with(file_tool("Edit", PROTECTED), env) is None


def test_repair_branch_without_a_round_gets_no_approval(tmp_path: Path) -> None:
    switch_branch("repair/stripe/lane-1")
    env = fake_orchestra(tmp_path / "bin", "repair/stripe/lane-1", approval("current", [PROTECTED]))
    out = decision_with(file_tool("Edit", PROTECTED), env)
    assert out is not None
    assert "no blueprint declares it" in out["permissionDecisionReason"]


@pytest.mark.parametrize(
    "branch", ["phase/stripe", "main", "task/stripe/edit", "repair/stripe/r1/lane-1"]
)
def test_always_human_path_is_denied_on_every_branch(tmp_path: Path, branch: str) -> None:
    if branch != "main":
        switch_branch(branch)
    else:
        git(REPO_ROOT, "checkout", "-q", "-b", "main")
    env = fake_orchestra(tmp_path / "bin", branch, approval("current", [PROTECTED]))
    out = decision_with(file_tool("Edit", ALWAYS_HUMAN), env)
    assert out is not None
    assert out["permissionDecision"] == "deny"
    assert ALWAYS_HUMAN in out["permissionDecisionReason"]


@pytest.mark.parametrize(
    ("body", "exit_code"),
    [
        (approval("current", [PROTECTED]), 2),
        ("not json", 0),
        (json.dumps({"phase": "stripe", "approval": "current"}), 0),
    ],
)
def test_failed_approval_lookup_is_denied(tmp_path: Path, body: str, exit_code: int) -> None:
    switch_branch("phase/stripe")
    env = fake_orchestra(tmp_path / "bin", "phase/stripe", body, exit_code)
    assert "failed closed" in denial_reason(run_hook(file_tool("Edit", PROTECTED), env))


def reason_body(approval_state: str, declared: list[str]) -> str:
    return json.dumps(
        {
            "phase": "stripe",
            "approval": approval_state,
            "declared": declared,
            "allowed": [],
            "always_human": [ALWAYS_HUMAN],
        }
    )


@pytest.mark.parametrize(
    ("path", "state", "declared", "expected"),
    [
        (ALWAYS_HUMAN, "current", [ALWAYS_HUMAN], "only the user may change it"),
        (PROTECTED, "current", ["docs/**"], "no blueprint declares it"),
        (PROTECTED, "missing", [PROTECTED], "no approval covers it"),
        (PROTECTED, "stale", [PROTECTED], "approval is stale"),
    ],
)
def test_refusal_names_reason(
    tmp_path: Path, path: str, state: str, declared: list[str], expected: str
) -> None:
    switch_branch("phase/stripe")
    env = fake_orchestra(tmp_path / "bin", "phase/stripe", reason_body(state, declared))
    out = decision_with(file_tool("Edit", path), env)
    assert out is not None
    assert path in out["permissionDecisionReason"]
    assert expected in out["permissionDecisionReason"]


@pytest.mark.parametrize(
    "path",
    [
        ".claude/gate-protected-paths.txt",
        ".claude/hooks/gate_file_guard.py",
        ".claude/settings.json",
    ],
)
def test_always_human_path_denied_when_cli_allows_it(tmp_path: Path, path: str) -> None:
    switch_branch("phase/stripe")
    body = json.dumps(
        {
            "phase": "stripe",
            "approval": "current",
            "declared": [path],
            "allowed": [path],
            "always_human": [],
        }
    )
    env = fake_orchestra(tmp_path / "bin", "phase/stripe", body)
    out = decision_with(file_tool("Edit", path), env)
    assert out is not None
    assert "only the user may change it" in out["permissionDecisionReason"]


def test_protected_path_on_main_is_denied_as_undeclared(tmp_path: Path) -> None:
    git(REPO_ROOT, "checkout", "-q", "-b", "main")
    env = fake_orchestra(tmp_path / "bin", "main", "not json", 2)
    out = decision_with(file_tool("Edit", PROTECTED), env)
    assert out is not None
    assert "no blueprint declares it" in out["permissionDecisionReason"]
    assert "failed closed" not in out["permissionDecisionReason"]


def test_failed_lookup_message_includes_the_cli_error(tmp_path: Path) -> None:
    switch_branch("phase/stripe")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "orchestra"
    exe.write_text("#!/bin/sh\necho 'phase store is locked' >&2\nexit 1\n")
    exe.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    assert "phase store is locked" in denial_reason(run_hook(file_tool("Edit", PROTECTED), env))


def test_refusal_prints_the_reason_from_the_cli(tmp_path: Path) -> None:
    switch_branch("phase/stripe")
    body = json.dumps(
        {
            "phase": "stripe",
            "approval": "stale",
            "reason": "reviewed inputs changed",
            "declared": [PROTECTED],
            "allowed": [],
            "always_human": [ALWAYS_HUMAN],
        }
    )
    env = fake_orchestra(tmp_path / "bin", "phase/stripe", body)
    out = decision_with(file_tool("Edit", PROTECTED), env)
    assert out is not None
    assert "reviewed inputs changed" in out["permissionDecisionReason"]


def add_worktree(root: Path, branch: str) -> Path:
    identity = ("-c", "user.email=t@example.com", "-c", "user.name=t")
    git(REPO_ROOT, *identity, "commit", "-q", "--allow-empty", "-m", "base")
    git(REPO_ROOT, "worktree", "add", "-q", "-b", branch, str(root))
    return root


@pytest.mark.parametrize("path", [PROTECTED, ALWAYS_HUMAN])
def test_protected_path_in_a_linked_worktree_is_denied(tmp_path: Path, path: str) -> None:
    tree = add_worktree(tmp_path / "tree", "fix/other")
    assert is_denied(file_tool("Edit", str(tree / path)))


def test_declared_path_in_a_task_worktree_uses_the_worktree_branch(tmp_path: Path) -> None:
    branch = "task/stripe/edit"
    tree = add_worktree(tmp_path / "tree", branch)
    env = fake_orchestra(tmp_path / "bin", branch, approval("current", [PROTECTED]))
    assert decision_with(file_tool("Edit", str(tree / PROTECTED)), env) is None


def test_always_human_path_in_a_task_worktree_is_denied(tmp_path: Path) -> None:
    branch = "task/stripe/edit"
    tree = add_worktree(tmp_path / "tree", branch)
    env = fake_orchestra(tmp_path / "bin", branch, approval("current", [ALWAYS_HUMAN]))
    out = decision_with(file_tool("Edit", str(tree / ALWAYS_HUMAN)), env)
    assert out is not None
    assert "only the user may change it" in out["permissionDecisionReason"]


def test_protected_name_in_another_repository_is_allowed(tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    git(other, "init", "-q")
    assert decision(file_tool("Edit", str(other / PROTECTED))) is None


def test_worktree_with_a_failing_git_lookup_is_denied(tmp_path: Path) -> None:
    tree = add_worktree(tmp_path / "tree", "fix/broken")
    (tree / ".git").write_text(f"gitdir: {tmp_path / 'missing'}\n")
    result = run_hook(file_tool("Edit", str(tree / PROTECTED)))
    assert "failed closed" in denial_reason(result)


def test_protected_path_in_a_worktree_inside_the_checkout_is_denied() -> None:
    tree = add_worktree(REPO_ROOT / ".claude" / "worktrees" / "nested", "fix/nested")
    out = decision(file_tool("Edit", str(tree / PROTECTED)))
    assert out is not None
    assert "no blueprint declares it" in out["permissionDecisionReason"]

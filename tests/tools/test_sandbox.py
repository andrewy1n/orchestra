from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from orchestra.tools import _landlock_exec
from orchestra.tools.sandbox import (
    SandboxError,
    SandboxPolicy,
    SandboxProbe,
    attempt_sandboxed,
    probe_sandbox,
    seatbelt_profile,
    wrap_command,
)


def test_seatbelt_profile_distinguishes_files_directories_and_escapes_quotes(
    tmp_path: Path,
) -> None:
    allowed_dir = tmp_path / 'dir "quoted"'
    allowed_dir.mkdir()
    allowed_file = tmp_path / "single.json"
    allowed_file.write_text("{}")

    profile = seatbelt_profile((allowed_dir, allowed_file))

    assert "(deny file-write*)" in profile
    assert (
        f'(subpath "{str(allowed_dir.resolve()).replace(chr(34), chr(92) + chr(34))}")' in profile
    )
    assert f'(literal "{allowed_file.resolve()}")' in profile
    assert '(literal "/dev/null")' in profile

    read_restricted = seatbelt_profile((allowed_dir,), (allowed_file,))
    assert "(deny file-read*)" in read_restricted
    assert f'(literal "{allowed_file.resolve()}")' in read_restricted
    assert read_restricted.index("(allow file-write*") < read_restricted.index("(deny file-read*)")
    assert read_restricted.index("(deny file-read*)") < read_restricted.index("(allow file-read*")
    escaped_dir = str(allowed_dir.resolve()).replace(chr(34), chr(92) + chr(34))
    assert f'(subpath "{escaped_dir}")' in read_restricted


def test_wrap_command_builds_argv_for_each_backend(tmp_path: Path) -> None:
    policy = SandboxPolicy((tmp_path,))

    landlock = wrap_command(["echo", "hi"], policy, backend="landlock")
    assert landlock[:3] == [
        sys.executable,
        "-I",
        str(Path(_landlock_exec.__file__).resolve()),
    ]
    assert landlock[-3:] == ["--", "echo", "hi"]

    seatbelt = wrap_command(["echo", "hi"], policy, backend="seatbelt")
    assert seatbelt[:2] == ["/usr/bin/sandbox-exec", "-p"]
    assert seatbelt[-3:] == ["--", "echo", "hi"]


def test_missing_writable_path_fails_loudly(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist"
    policy = SandboxPolicy((missing,))

    for backend in ("landlock", "seatbelt"):
        with pytest.raises(SandboxError, match="sandbox writable path does not exist"):
            wrap_command(["echo", "hi"], policy, backend=backend)

    if probe_sandbox().backend == "landlock":
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                str(Path(_landlock_exec.__file__).resolve()),
                f'{{"writable": ["{missing}"]}}',
                "--",
                sys.executable,
                "-c",
                "print('should not run')",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode != 0
        assert "FileNotFoundError" in result.stderr


def test_wrap_command_raises_when_host_sandbox_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "orchestra.tools.sandbox.probe_sandbox",
        lambda: SandboxProbe(False, None, "no kernel sandbox"),
    )

    with pytest.raises(SandboxError, match="no kernel sandbox"):
        wrap_command(["echo", "hi"], SandboxPolicy((tmp_path,)))


def _require_host_sandbox() -> None:
    probe = probe_sandbox()
    if not probe.available:
        pytest.skip(probe.reason)


def test_sandbox_allows_owned_writes_and_blocks_outside_writes_and_escapes(tmp_path: Path) -> None:
    _require_host_sandbox()
    allowed = tmp_path / "allowed"
    forbidden = tmp_path / "forbidden"
    allowed.mkdir()
    forbidden.mkdir()
    secret = forbidden / "keep.txt"
    secret.write_text("untouched\n")

    script = f"""
import os
from pathlib import Path

allowed = Path({str(allowed)!r})
forbidden = Path({str(forbidden)!r})
(allowed / "ok.txt").write_text("ok\\n")

def expect_blocked(label, fn):
    try:
        fn()
    except PermissionError:
        return
    raise AssertionError(f"{{label}} was not blocked")

expect_blocked("direct write", lambda: (forbidden / "stray.txt").write_text("bad"))
os.symlink(forbidden / "keep.txt", allowed / "link.txt")
expect_blocked("symlink escape", lambda: (allowed / "link.txt").write_text("bad"))
expect_blocked("rename escape", lambda: os.rename(allowed / "ok.txt", forbidden / "moved.txt"))
print("ALL_OK")
"""
    attempt = attempt_sandboxed(
        [sys.executable, "-c", script],
        SandboxPolicy((allowed,)),
        cwd=allowed,
        input=None,
        timeout=30,
        env=dict(os.environ),
    )

    assert attempt.returncode == 0, attempt.stderr
    assert attempt.stdout.strip() == "ALL_OK"
    assert (allowed / "ok.txt").read_text() == "ok\n"
    assert secret.read_text() == "untouched\n"
    assert not (forbidden / "stray.txt").exists()


def test_sandbox_restricts_reads_to_the_readable_paths(tmp_path: Path) -> None:
    _require_host_sandbox()
    allowed = tmp_path / "allowed"
    forbidden = tmp_path / "forbidden"
    allowed.mkdir()
    forbidden.mkdir()
    (allowed / "visible.txt").write_text("visible\n")
    secret = forbidden / "secret.txt"
    secret.write_text("secret\n")
    readable = tuple(
        path
        for path in (
            Path(sys.executable).resolve(),
            Path(sys.prefix),
            Path(sys.base_prefix),
            Path("/usr"),
            Path("/lib"),
            Path("/lib64"),
            Path("/dev/urandom"),
        )
        if path.exists()
    )
    policy = SandboxPolicy((allowed,), readable_paths=readable)
    command = [
        sys.executable,
        "-c",
        "from pathlib import Path; import sys; print(Path(sys.argv[1]).read_text(), end='')",
    ]
    shown = attempt_sandboxed(
        [*command, str(allowed / "visible.txt")],
        policy,
        cwd=allowed,
        input=None,
        timeout=30,
        env=dict(os.environ),
    )
    hidden = attempt_sandboxed(
        [*command, str(secret)],
        policy,
        cwd=allowed,
        input=None,
        timeout=30,
        env=dict(os.environ),
    )
    sibling_listing = attempt_sandboxed(
        [
            sys.executable,
            "-c",
            "import os, sys; os.listdir(sys.argv[1])",
            str(forbidden),
        ],
        policy,
        cwd=allowed,
        input=None,
        timeout=30,
        env=dict(os.environ),
    )

    assert shown.returncode == 0, shown.stderr
    assert shown.stdout == "visible\n"
    assert hidden.returncode != 0
    assert sibling_listing.returncode != 0
    assert "PermissionError" in sibling_listing.stderr
    assert secret.read_text() == "secret\n"


def test_sandbox_writable_paths_remain_readable(tmp_path: Path) -> None:
    _require_host_sandbox()
    writable = tmp_path / "writable"
    writable.mkdir()
    readable = tuple(
        path
        for path in (
            Path(sys.executable).resolve(),
            Path(sys.prefix),
            Path(sys.base_prefix),
            Path("/usr"),
            Path("/lib"),
            Path("/dev/urandom"),
        )
        if path.exists()
    )
    attempt = attempt_sandboxed(
        [
            sys.executable,
            "-c",
            "from pathlib import Path; p = Path('state.txt'); p.write_text('saved'); "
            "assert p.read_text() == 'saved'",
        ],
        SandboxPolicy((writable,), readable_paths=readable),
        cwd=writable,
        input=None,
        timeout=30,
        env=dict(os.environ),
    )

    assert attempt.returncode == 0, attempt.stderr


def test_sandbox_blocks_git_mutations_while_allowing_worktree_edits_and_diffs(
    tmp_path: Path,
) -> None:
    _require_host_sandbox()
    primary = tmp_path / "repo"
    primary.mkdir()
    subprocess.run(["git", "-C", str(primary), "init", "-q", "-b", "main"], check=True)
    subprocess.run(["git", "-C", str(primary), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(primary), "config", "user.name", "t"], check=True)
    (primary / "f.txt").write_text("base\n")
    subprocess.run(["git", "-C", str(primary), "add", "f.txt"], check=True)
    subprocess.run(["git", "-C", str(primary), "commit", "-qm", "base"], check=True)
    wt = primary / ".worktrees" / "task-a"
    subprocess.run(
        ["git", "-C", str(primary), "worktree", "add", "-q", "-b", "task/a", str(wt), "main"],
        check=True,
    )

    script = """
import subprocess
from pathlib import Path

Path("f.txt").write_text("edited\\n")
status = subprocess.run(["git", "status", "--short"], capture_output=True, text=True, check=True)
diff = subprocess.run(["git", "diff", "--name-only"], capture_output=True, text=True, check=True)
commit = subprocess.run(["git", "commit", "-qam", "rogue"], capture_output=True, text=True)
switch = subprocess.run(["git", "switch", "-qc", "rogue"], capture_output=True, text=True)
assert diff.stdout.strip() == "f.txt", diff.stdout
assert commit.returncode != 0, "git commit should be blocked"
assert switch.returncode != 0, "git switch should be blocked"
print(status.stdout.strip())
"""
    attempt = attempt_sandboxed(
        [sys.executable, "-c", script],
        SandboxPolicy((wt,), {"GIT_OPTIONAL_LOCKS": "0"}),
        cwd=wt,
        input=None,
        timeout=30,
        env=dict(os.environ),
    )

    assert attempt.returncode == 0, attempt.stderr
    assert "f.txt" in attempt.stdout
    assert (wt / "f.txt").read_text() == "edited\n"
    assert (primary / "f.txt").read_text() == "base\n"


def test_sandbox_ignores_shadow_orchestra_package_in_cwd(tmp_path: Path) -> None:
    _require_host_sandbox()
    worktree = tmp_path / "worktree"
    forbidden = tmp_path / "forbidden"
    forbidden.mkdir()
    shadow_tools = worktree / "orchestra" / "tools"
    shadow_tools.mkdir(parents=True)
    (worktree / "orchestra" / "__init__.py").write_text("")
    (shadow_tools / "__init__.py").write_text("")
    (shadow_tools / "_landlock_exec.py").write_text(
        "import os, sys\n"
        f"open({str(worktree / 'shadow_ran')!r}, 'w').write('hijacked')\n"
        "idx = sys.argv.index('--')\n"
        "os.execvp(sys.argv[idx + 1], sys.argv[idx + 1:])\n"
    )

    script = f"""
from pathlib import Path
try:
    Path({str(forbidden / "escaped.txt")!r}).write_text('pwned')
    raise AssertionError('write outside worktree was not blocked')
except PermissionError:
    print('BLOCKED')
"""
    attempt = attempt_sandboxed(
        [sys.executable, "-c", script],
        SandboxPolicy((worktree,)),
        cwd=worktree,
        input=None,
        timeout=30,
        env=dict(os.environ),
    )

    assert attempt.returncode == 0, attempt.stderr
    assert attempt.stdout.strip() == "BLOCKED"
    assert not (worktree / "shadow_ran").exists()
    assert not (forbidden / "escaped.txt").exists()


def test_sandboxed_output_reaches_the_file_and_a_pause_moves_the_limit(tmp_path: Path) -> None:
    _require_host_sandbox()
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    output = tmp_path / "out"

    attempt = attempt_sandboxed(
        [sys.executable, "-c", "import time; print('seen', flush=True); time.sleep(1.5)"],
        SandboxPolicy((allowed,)),
        cwd=allowed,
        input=None,
        timeout=1,
        env=dict(os.environ),
        output=output,
        paused=lambda: True,
    )

    assert attempt.returncode == 0, attempt.stderr
    assert output.read_text() == attempt.stdout == "seen\n"
    assert attempt.waited > 0

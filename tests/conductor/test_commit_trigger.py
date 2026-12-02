from __future__ import annotations

import json
from pathlib import Path

from orchestra import cli
from orchestra.tools import Git

BASE = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

"""


def _repo(root: Path) -> Git:
    git = Git(root)
    git.run("init", "-q")
    git.run("config", "user.email", "t@example.com")
    git.run("config", "user.name", "t")
    git.run("config", "commit.gpgsign", "false")
    (root / "README.md").write_text("seed\n", encoding="utf-8")
    git.run("add", "README.md")
    git.run("commit", "-q", "-m", "seed")
    return git


def _stage(root: Path, git: Git, *names: str) -> None:
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{name}\n", encoding="utf-8")
    git.run("add", *names)


def _check(
    check_id: str,
    command: str,
    *,
    gate: str | None = None,
    scope: list[str] | None = None,
    timeout: int | None = None,
) -> str:
    body = f"[checks.{check_id}]\nkind = \"static\"\ncommand = '{command}'\n"
    if gate:
        body += f'gate = "{gate}"\n'
    if scope:
        body += "scope = [" + ", ".join(f'"{s}"' for s in scope) + "]\n"
    if timeout:
        body += f"timeout = {timeout}\n"
    return body + "\n"


def _level(name: str, trigger: str, checks: list[str]) -> str:
    listed = ", ".join(f'"{c}"' for c in checks)
    return f'[levels.{name}]\ntrigger = "{trigger}"\nbudget = 60\nchecks = [{listed}]\n\n'


def _config(root: Path, body: str) -> None:
    (root / "orchestra.toml").write_text(BASE + body, encoding="utf-8")


def _commit_run(root: Path, capsys) -> tuple[int, str, str]:
    code = cli.main(["levels", "run", "--cwd", str(root), "--trigger", "commit"])
    out, err = capsys.readouterr()
    return code, out, err


def _has_line(err: str, check_id: str, status: str) -> bool:
    return any(check_id in line and status in line for line in err.splitlines())


def _statuses(out: str) -> dict[str, str]:
    return {r["check_id"]: r["status"] for r in json.loads(out)["results"]}


def test_commit_runs_every_commit_check_of_every_commit_level(tmp_path: Path, capsys) -> None:
    git = _repo(tmp_path)
    _config(
        tmp_path,
        _check("one", f"touch {tmp_path}/ran-one")
        + _check("two", f"touch {tmp_path}/ran-two")
        + _check("three", f"touch {tmp_path}/ran-three")
        + _level("fast", "commit", ["one", "two"])
        + _level("extra", "commit", ["three"]),
    )
    _stage(tmp_path, git, "a.py")
    code, out, err = _commit_run(tmp_path, capsys)
    assert code == 0, err
    assert (tmp_path / "ran-one").exists()
    assert (tmp_path / "ran-two").exists()
    assert (tmp_path / "ran-three").exists()
    assert _statuses(out) == {"one": "pass", "two": "pass", "three": "pass"}
    assert "not fired" not in err


def test_commit_runs_every_commit_check_and_prints_a_line_per_check(tmp_path: Path, capsys) -> None:
    git = _repo(tmp_path)
    _config(
        tmp_path,
        _check("one", "true") + _check("two", "true") + _level("fast", "commit", ["one", "two"]),
    )
    _stage(tmp_path, git, "a.py")
    code, _out, err = _commit_run(tmp_path, capsys)
    assert code == 0, err
    assert "not fired" not in err
    assert _has_line(err, "one", "pass")
    assert _has_line(err, "two", "pass")


def test_commit_with_no_commit_level_exits_zero(tmp_path: Path, capsys) -> None:
    git = _repo(tmp_path)
    _config(tmp_path, _check("ok", "false") + _level("phase", "phase-verify", ["ok"]))
    _stage(tmp_path, git, "a.py")
    code, out, err = _commit_run(tmp_path, capsys)
    assert code == 0, err
    assert json.loads(out)["results"] == []
    assert "not fired" not in err


def test_commit_refuses_on_blocking_failure(tmp_path: Path, capsys) -> None:
    git = _repo(tmp_path)
    _config(
        tmp_path,
        _check("good", "true")
        + _check("bad", "exit 3")
        + _level("fast", "commit", ["good", "bad"]),
    )
    _stage(tmp_path, git, "a.py")
    code, out, err = _commit_run(tmp_path, capsys)
    assert code == 1
    assert _statuses(out) == {"good": "pass", "bad": "fail"}
    assert "not fired" not in err
    assert _has_line(err, "bad", "fail")


def test_commit_refuses_on_blocking_timeout(tmp_path: Path, capsys) -> None:
    git = _repo(tmp_path)
    _config(
        tmp_path,
        _check("slow", "sleep 30", timeout=1) + _level("fast", "commit", ["slow"]),
    )
    _stage(tmp_path, git, "a.py")
    code, out, err = _commit_run(tmp_path, capsys)
    assert code == 1
    assert _statuses(out) == {"slow": "timeout"}
    assert "not fired" not in err
    assert _has_line(err, "slow", "timeout")


def test_commit_refuses_nothing_on_advisory_failure_and_warns(tmp_path: Path, capsys) -> None:
    git = _repo(tmp_path)
    _config(
        tmp_path,
        _check("soft", "exit 1", gate="advise") + _level("fast", "commit", ["soft"]),
    )
    _stage(tmp_path, git, "a.py")
    code, out, err = _commit_run(tmp_path, capsys)
    assert code == 0, err
    assert _statuses(out) == {"soft": "fail"}
    assert "not fired" not in err
    assert any("warning" in line and "soft" in line for line in err.splitlines())


def test_commit_scoped_check_gets_only_staged_paths_in_scope(tmp_path: Path, capsys) -> None:
    git = _repo(tmp_path)
    _stage(tmp_path, git, "src/committed.py")
    git.run("commit", "-q", "-m", "earlier")
    _config(
        tmp_path,
        _check(
            "scoped",
            f"echo {{files}} > {tmp_path}/seen.txt",
            scope=["src/**"],
        )
        + _level("fast", "commit", ["scoped"]),
    )
    _stage(tmp_path, git, "src/staged.py", "docs/staged.md")
    (tmp_path / "src" / "unstaged.py").write_text("x\n", encoding="utf-8")
    code, _out, err = _commit_run(tmp_path, capsys)
    assert code == 0, err
    assert "not fired" not in err
    seen = (tmp_path / "seen.txt").read_text(encoding="utf-8").split()
    assert seen == ["src/staged.py"]


def test_commit_staged_paths_skip_check_without_in_scope_path_and_do_not_block(
    tmp_path: Path, capsys
) -> None:
    git = _repo(tmp_path)
    _config(
        tmp_path,
        _check("scoped", "exit 9", scope=["src/**"])
        + _check("always", "true")
        + _level("fast", "commit", ["scoped", "always"]),
    )
    _stage(tmp_path, git, "docs/only.md")
    code, out, err = _commit_run(tmp_path, capsys)
    assert code == 0, err
    assert _statuses(out) == {"scoped": "skip", "always": "pass"}
    assert "not fired" not in err
    assert _has_line(err, "scoped", "skip")

from __future__ import annotations

import io
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest
from canon_support import make_project

from orchestra import cli
from orchestra.conductor.verification.levels import edit
from orchestra.tools import Git

CLAUDE = "claude"
CURSOR = "cursor"
OPENCODE = "opencode"
HOSTS = (CLAUDE, CURSOR, OPENCODE)
DID_NOT_PASS = "did not pass"
FEEDBACK_LIMIT = 10_000

BASE = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

"""


@dataclass(frozen=True)
class Result:
    code: int
    out: str


Run = Callable[[str, str], Result]


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def _check(
    check_id: str,
    command: str,
    *,
    scope: list[str] | None = None,
    timeout: int | None = None,
    gate: str | None = None,
) -> str:
    body = f'[checks.{check_id}]\nkind = "static"\ncommand = """{command}"""\n'
    if scope is not None:
        body += "scope = [" + ", ".join(f'"{s}"' for s in scope) + "]\n"
    if timeout is not None:
        body += f"timeout = {timeout}\n"
    if gate is not None:
        body += f'gate = "{gate}"\n'
    return body + "\n"


def _level(name: str, checks: list[str], *, trigger: str = "edit", budget: int = 60) -> str:
    listed = ", ".join(f'"{c}"' for c in checks)
    return f'[levels.{name}]\ntrigger = "{trigger}"\nbudget = {budget}\nchecks = [{listed}]\n\n'


def _failing(check_id: str = "lint-broken", message: str = "boom-detail") -> str:
    return _check(check_id, f"echo {message}; exit 1") + _level("hook", [check_id])


def _write(root: Path, body: str) -> None:
    (root / "orchestra.toml").write_text(BASE + body, encoding="utf-8")


def _file(root: Path, name: str = "src/a.py") -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{name}\n", encoding="utf-8")
    return path


def _payload(host: str, root: Path, edited: Path) -> dict[str, object]:
    if host == CLAUDE:
        return {
            "hook_event_name": "PostToolUse",
            "tool_name": "Edit",
            "cwd": str(root),
            "tool_input": {"file_path": str(edited)},
        }
    if host == CURSOR:
        return {
            "hook_event_name": "postToolUse",
            "tool_name": "Write",
            "workspace_roots": [str(root)],
            "tool_input": {"file_path": str(edited)},
        }
    return {"cwd": str(root), "file": str(edited)}


def _feedback(host: str, result: Result) -> str:
    assert result.code == 0
    assert result.out.strip(), "expected hook feedback, got no output"
    if host == OPENCODE:
        with pytest.raises(json.JSONDecodeError):
            json.loads(result.out)
        return result.out
    parsed: object = json.loads(result.out)
    assert _is_object(parsed)
    if host == CURSOR:
        assert set(parsed) == {"additional_context"}
        text = parsed["additional_context"]
    else:
        assert set(parsed) == {"hookSpecificOutput"}
        inner = parsed["hookSpecificOutput"]
        assert _is_object(inner)
        assert set(inner) == {"hookEventName", "additionalContext"}
        assert inner["hookEventName"] == "PostToolUse"
        text = inner["additionalContext"]
    assert isinstance(text, str)
    return text


@pytest.fixture()
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    Git(root).run("init", "-q")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    return root


@pytest.fixture()
def run(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Run:
    def invoke(host: str, stdin: str) -> Result:
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
        capsys.readouterr()
        code = cli.main(["hook-edit", f"--{host}"])
        return Result(code, capsys.readouterr().out)

    return invoke


def _edit(run: Run, host: str, root: Path, edited: Path) -> Result:
    return run(host, json.dumps(_payload(host, root, edited)))


@pytest.mark.parametrize("host", HOSTS)
def test_edit_runs_every_check_of_every_edit_level(
    host: str, repo: Path, tmp_path: Path, run: Run
) -> None:
    ran = tmp_path / "ran"
    _write(
        repo,
        _check("one", f"echo one {{files}} >> {ran}")
        + _check("two", f"echo two {{files}} >> {ran}")
        + _check("three", f"echo three {{files}} >> {ran}")
        + _check("staged", f"echo staged >> {ran}")
        + _level("first", ["one", "two"])
        + _level("second", ["three"])
        + _level("commit", ["staged"], trigger="commit"),
    )
    result = _edit(run, host, repo, _file(repo))
    assert ran.exists(), "no edit check ran"
    assert sorted(ran.read_text(encoding="utf-8").splitlines()) == [
        "one src/a.py",
        "three src/a.py",
        "two src/a.py",
    ]
    assert result == Result(0, "")


@pytest.mark.parametrize("host", HOSTS)
def test_failed_checks_are_each_named_with_their_output(host: str, repo: Path, run: Run) -> None:
    _write(
        repo,
        _check("lint-broken", "echo lint-detail; exit 1")
        + _check("types-broken", "echo types-detail >&2; exit 2", gate="advise")
        + _check("silent-broken", "exit 1")
        + _check("healthy", "echo healthy-noise")
        + _level("hook", ["lint-broken", "types-broken", "silent-broken", "healthy"]),
    )
    text = _feedback(host, _edit(run, host, repo, _file(repo)))
    for expected in ("lint-broken", "lint-detail", "types-broken", "types-detail", "silent-broken"):
        assert expected in text
    assert "healthy-noise" not in text


@pytest.mark.parametrize("host", HOSTS)
def test_timed_out_and_cancelled_checks_are_named_with_partial_output(
    host: str, repo: Path, run: Run
) -> None:
    _write(
        repo,
        _check("sluggish", "echo timeout-detail; sleep 30", timeout=1)
        + _check("endless", "echo cancel-detail; sleep 30")
        + _check("never-started", "true")
        + _level("hook", ["sluggish", "endless", "never-started"], budget=3),
    )
    text = _feedback(host, _edit(run, host, repo, _file(repo)))
    for expected in ("sluggish", "timeout-detail", "endless", "cancel-detail", "never-started"):
        assert expected in text


@pytest.mark.parametrize("kind", ["human", "review"])
@pytest.mark.parametrize("host", HOSTS)
def test_check_awaiting_input_is_named(host: str, kind: str, repo: Path, run: Run) -> None:
    _write(
        repo,
        f'[checks.needs-person]\nkind = "{kind}"\nplugin = "unit"\n\n'
        + _level("hook", ["needs-person"]),
    )
    text = _feedback(host, _edit(run, host, repo, _file(repo)))
    assert "needs-person: awaiting-input" in text


@pytest.mark.parametrize("host", HOSTS)
def test_long_check_output_is_reported_as_a_bounded_tail(host: str, repo: Path, run: Run) -> None:
    _write(
        repo,
        _check(
            "loud", "echo THE-START; head -c 100000 /dev/zero | tr '\\\\0' x; echo THE-END; exit 1"
        )
        + _level("hook", ["loud"]),
    )
    text = _feedback(host, _edit(run, host, repo, _file(repo)))
    assert "loud" in text
    assert "THE-END" in text
    assert "THE-START" not in text
    assert len(text) < FEEDBACK_LIMIT


@pytest.mark.parametrize("host", HOSTS)
def test_passing_and_skipped_checks_print_nothing(
    host: str, repo: Path, tmp_path: Path, run: Run
) -> None:
    ran = tmp_path / "ran"
    skipped = tmp_path / "skipped"
    _write(
        repo,
        _check("ok", f"echo noise; touch {ran}")
        + _check("web", f"touch {skipped}; exit 1", scope=["web/**"])
        + _level("hook", ["ok", "web"]),
    )
    result = _edit(run, host, repo, _file(repo))
    assert ran.exists(), "the passing check never ran"
    assert not skipped.exists()
    assert result == Result(0, "")


@pytest.mark.parametrize("host", HOSTS)
def test_repo_without_an_edit_level_prints_nothing(host: str, repo: Path, run: Run) -> None:
    edited = _file(repo)
    _write(repo, _failing())
    assert "lint-broken" in _feedback(host, _edit(run, host, repo, edited))
    _write(repo, _check("staged", "false") + _level("commit", ["staged"], trigger="commit"))
    assert _edit(run, host, repo, edited) == Result(0, "")


@pytest.mark.parametrize("host", HOSTS)
def test_repo_without_orchestra_toml_stays_silent(host: str, repo: Path, run: Run) -> None:
    edited = _file(repo)
    _write(repo, _failing())
    assert "lint-broken" in _feedback(host, _edit(run, host, repo, edited))
    (repo / "orchestra.toml").unlink()
    assert _edit(run, host, repo, edited) == Result(0, "")


@pytest.mark.parametrize("host", HOSTS)
def test_file_outside_the_repo_prints_nothing(
    host: str, repo: Path, tmp_path: Path, run: Run
) -> None:
    _write(repo, _failing())
    assert "lint-broken" in _feedback(host, _edit(run, host, repo, _file(repo)))
    assert _edit(run, host, repo, _file(tmp_path, "outside.py")) == Result(0, "")


@pytest.mark.parametrize("key", ["file_path", "path"])
def test_cursor_reads_the_edited_file_from_either_tool_input_key(
    key: str, repo: Path, run: Run
) -> None:
    _write(repo, _check("named", "echo {files}; exit 1") + _level("hook", ["named"]))
    payload = _payload(CURSOR, repo, _file(repo))
    payload["tool_input"] = {key: str(repo / "src/a.py"), "contents": "x"}
    text = _feedback(CURSOR, run(CURSOR, json.dumps(payload)))
    assert "src/a.py" in text


def test_cursor_falls_back_to_cwd_without_workspace_roots(repo: Path, run: Run) -> None:
    _write(repo, _failing())
    payload = _payload(CURSOR, repo, _file(repo))
    del payload["workspace_roots"]
    payload["cwd"] = str(repo)
    assert "lint-broken" in _feedback(CURSOR, run(CURSOR, json.dumps(payload)))


def test_cursor_prefers_the_first_workspace_root_over_cwd(
    repo: Path, tmp_path: Path, run: Run
) -> None:
    _write(repo, _failing())
    payload = _payload(CURSOR, repo, _file(repo))
    payload["cwd"] = str(tmp_path / "elsewhere")
    assert "lint-broken" in _feedback(CURSOR, run(CURSOR, json.dumps(payload)))


@pytest.mark.parametrize("host", HOSTS)
def test_subdirectory_cwd_runs_the_checks_of_the_git_top_level(
    host: str, repo: Path, run: Run
) -> None:
    _write(repo, _check("named", "echo {files}; exit 1") + _level("hook", ["named"]))
    edited = _file(repo, "src/pkg/a.py")
    text = _feedback(host, _edit(run, host, repo / "src", edited))
    assert "named" in text
    assert "src/pkg/a.py" in text


@pytest.mark.parametrize("host", HOSTS)
def test_relative_edited_file_resolves_against_a_subdirectory_cwd(
    host: str, repo: Path, run: Run
) -> None:
    _write(repo, _check("named", "echo {files}; exit 1") + _level("hook", ["named"]))
    _file(repo, "src/pkg/a.py")
    text = _feedback(host, _edit(run, host, repo / "src", Path("pkg/a.py")))
    assert "src/pkg/a.py" in text


@pytest.mark.parametrize("host", HOSTS)
def test_directory_outside_git_is_used_as_the_repo(host: str, tmp_path: Path, run: Run) -> None:
    root = tmp_path / "plain"
    root.mkdir()
    _write(root, _failing())
    assert "lint-broken" in _feedback(host, _edit(run, host, root, _file(root)))


@pytest.mark.parametrize("host", HOSTS)
def test_failing_block_gate_check_never_blocks_the_edit(host: str, repo: Path, run: Run) -> None:
    _write(
        repo,
        _check("strict", 'echo \'{"decision": "block"}\'; exit 2', gate="block")
        + _level("hook", ["strict"]),
    )
    edited = _file(repo)
    result = _edit(run, host, repo, edited)
    assert "strict" in _feedback(host, result)
    assert edited.read_text(encoding="utf-8") == "src/a.py\n"


@pytest.mark.parametrize("host", HOSTS)
@pytest.mark.parametrize("stdin", ["", "not json", "[1]", "{}"])
def test_bad_input_does_not_block_and_reports_checks_did_not_pass(
    host: str, stdin: str, repo: Path, run: Run
) -> None:
    text = _feedback(host, run(host, stdin))
    assert DID_NOT_PASS in text.lower()


@pytest.mark.parametrize("host", HOSTS)
def test_input_without_an_edited_file_does_not_block_and_reports_checks_did_not_pass(
    host: str, repo: Path, run: Run
) -> None:
    _write(repo, _check("ok", "true") + _level("hook", ["ok"]))
    payload = _payload(host, repo, _file(repo))
    if host == OPENCODE:
        del payload["file"]
    else:
        payload["tool_input"] = {}
    text = _feedback(host, run(host, json.dumps(payload)))
    assert DID_NOT_PASS in text.lower()


@pytest.mark.parametrize("host", HOSTS)
@pytest.mark.parametrize("config", ["not = [toml", BASE + '[levels.hook]\ntrigger = "edit"\n'])
def test_bad_config_does_not_block_and_reports_checks_did_not_pass(
    host: str, config: str, repo: Path, run: Run
) -> None:
    (repo / "orchestra.toml").write_text(config, encoding="utf-8")
    text = _feedback(host, _edit(run, host, repo, _file(repo)))
    assert DID_NOT_PASS in text.lower()


@pytest.mark.parametrize("host", HOSTS)
def test_runner_crash_does_not_block_and_reports_checks_did_not_pass(
    host: str, repo: Path, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    def crash(*_args: object) -> None:
        raise RuntimeError("kaboom")

    _write(repo, _check("ok", "true") + _level("hook", ["ok"]))
    monkeypatch.setattr(edit, "select_checks", crash)
    text = _feedback(host, _edit(run, host, repo, _file(repo)))
    assert DID_NOT_PASS in text.lower()
    assert "kaboom" in text


@pytest.mark.parametrize("host", HOSTS)
def test_edit_hook_writes_no_records(
    host: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: Run
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CANON_STORE", raising=False)
    root = tmp_path / "stored"
    project = make_project(root)
    _write(root, _failing())
    records = project.records()
    token = project.change_token()
    text = _feedback(host, _edit(run, host, root, _file(root)))
    assert "lint-broken" in text
    assert project.records() == records
    assert project.change_token() == token


@pytest.mark.parametrize("flags", [[], ["--claude", "--cursor"], ["--cursor", "--opencode"]])
def test_hook_edit_requires_exactly_one_host_flag(
    flags: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    with pytest.raises(SystemExit) as stop:
        cli.main(["hook-edit", *flags])
    assert stop.value.code == 2
    assert "hook-edit" in capsys.readouterr().err


def test_cursor_runs_the_checks_of_the_workspace_root_that_holds_the_file(
    repo: Path, tmp_path: Path, run: Run
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    Git(other).run("init", "-q")
    _write(repo, _check("named", "echo {files}; exit 1") + _level("hook", ["named"]))
    payload = _payload(CURSOR, repo, _file(repo))
    payload["workspace_roots"] = [str(other), str(repo)]
    assert "src/a.py" in _feedback(CURSOR, run(CURSOR, json.dumps(payload)))


def test_cursor_prefers_the_deepest_workspace_root_that_holds_the_file(
    repo: Path, run: Run
) -> None:
    nested = repo / "nested"
    nested.mkdir()
    Git(nested).run("init", "-q")
    _write(repo, _check("outer", "false") + _level("hook", ["outer"]))
    _write(nested, _check("inner", "false") + _level("hook", ["inner"]))
    payload = _payload(CURSOR, repo, _file(nested))
    payload["workspace_roots"] = [str(repo), str(nested)]
    text = _feedback(CURSOR, run(CURSOR, json.dumps(payload)))
    assert "inner" in text
    assert "outer" not in text

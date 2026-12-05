from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import make_project
from quarantine_support import signed, temporary_key, trust
from test_levels_cli import BASE, _run

from orchestra.canon.project import open_store
from orchestra.canon.types import JsonObject
from orchestra.conductor.verification.levels.quarantine import write_quarantine
from orchestra.tools import Git

REVIEW = '[checks.review]\nkind = "review"\nplugin = "review"\n\n'
ANALYZE = '[checks.analyze]\nkind = "static"\nplugin = "analyze"\n\n'


@pytest.fixture(autouse=True)
def _unpinned_store(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CANON_STORE", "ORCHESTRA_STORE"):
        monkeypatch.delenv(name, raising=False)


def _check(check_id: str, command: str, extra: str = "") -> str:
    return f"[checks.{check_id}]\nkind = \"static\"\ncommand = '{command}'\n{extra}\n"


def _level(
    name: str, checks: tuple[str, ...], trigger: str = "land", budget: int = 60, extra: str = ""
) -> str:
    listed = ", ".join(f'"{check}"' for check in checks)
    return (
        f'[levels.{name}]\ntrigger = "{trigger}"\nbudget = {budget}\nchecks = [{listed}]\n{extra}\n'
    )


def _catalog(root: Path, *blocks: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "orchestra.toml").write_text(BASE + "".join(blocks), encoding="utf-8")


def _level_run(
    root: Path, level: str, capsys: pytest.CaptureFixture[str], *extra: str
) -> tuple[int, dict, str]:
    argv = ["levels", "run", "--cwd", str(root), "--level", level, "--revision", "rev1", *extra]
    return _run(argv, capsys)


def _statuses(doc: dict) -> dict[str, str]:
    return {item["check_id"]: item["status"] for item in doc["results"]}


def _gates(doc: dict) -> dict[str, str]:
    return {item["check_id"]: item["gate"] for item in doc["results"]}


def _assert_refused(code: int, doc: dict, err: str, *named: str) -> None:
    assert code == 2, (doc, err)
    assert doc.get("ok") is not True
    for text in named:
        assert text in err


def test_runs_only_the_named_levels_checks_with_its_budget(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _catalog(
        tmp_path,
        _check("mine", "true"),
        _check("other", "touch other-ran"),
        _level("first", ("mine",), budget=41),
        _level("second", ("mine", "other"), budget=99),
    )
    code, doc, err = _level_run(tmp_path, "first", capsys)
    assert code == 0, err
    assert doc["ok"] is True
    assert doc.get("level") == "first"
    assert doc["trigger"] == "land"
    assert doc["warnings"] == []
    assert _statuses(doc) == {"mine": "pass"}
    assert doc["results"][0]["levels"] == ["first"]
    assert [(timing["name"], timing["budget_s"]) for timing in doc["levels"]] == [("first", 41)]
    assert not (tmp_path / "other-ran").exists()


@pytest.mark.parametrize(
    ("level", "code", "gate"), [("soft", 0, "advise"), ("hard", 1, "block")], ids=["soft", "hard"]
)
def test_applies_the_gate_of_the_named_level_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], level: str, code: int, gate: str
) -> None:
    _catalog(
        tmp_path,
        _check("bad", "exit 3"),
        _level("soft", ("bad",), extra='gate = "advise"'),
        _level("hard", ("bad",)),
    )
    actual, doc, err = _level_run(tmp_path, level, capsys)
    assert actual == code, err
    assert doc["ok"] is (code == 0)
    assert _gates(doc) == {"bad": gate}
    assert _statuses(doc) == {"bad": "fail"}


@pytest.mark.parametrize(("flag", "value"), [("--trigger", "land"), ("--check", "mine")])
def test_level_excludes_trigger_and_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], flag: str, value: str
) -> None:
    _catalog(tmp_path, _check("mine", "touch ran"), _level("first", ("mine",)))
    with pytest.raises(SystemExit) as stopped:
        _level_run(tmp_path, "first", capsys, flag, value)
    assert stopped.value.code == 2
    assert "not allowed with" in capsys.readouterr().err
    assert not (tmp_path / "ran").exists()


def test_level_refuses_a_phase(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _catalog(tmp_path, _check("mine", "touch ran"), _level("first", ("mine",)))
    code, doc, err = _level_run(tmp_path, "first", capsys, "--phase", "p1")
    _assert_refused(code, doc, err, "--phase")
    assert not (tmp_path / "ran").exists()


@pytest.mark.parametrize("name", ["nope", ""])
def test_unknown_level_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    _catalog(tmp_path, _check("mine", "touch ran"), _level("first", ("mine",)))
    code, doc, err = _level_run(tmp_path, name, capsys)
    _assert_refused(code, doc, err, "unknown level")
    assert not (tmp_path / "ran").exists()


def test_level_without_checks_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _catalog(tmp_path, _level("hollow", ()))
    code, doc, err = _level_run(tmp_path, "hollow", capsys)
    _assert_refused(code, doc, err, "hollow", "selects no check")


@pytest.mark.parametrize("trigger", ["task-close", "phase-verify"])
def test_base_diff_level_needs_a_base(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], trigger: str
) -> None:
    _catalog(tmp_path, _check("mine", "touch ran"), _level("diffed", ("mine",), trigger=trigger))
    code, doc, err = _level_run(tmp_path, "diffed", capsys)
    _assert_refused(code, doc, err, "--base")
    assert not (tmp_path / "ran").exists()


def test_base_diff_level_scopes_checks_to_the_base(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git = Git(tmp_path)
    git.text("init", "-q")
    _catalog(
        tmp_path,
        _check("changed", "echo {files} > seen", 'scope = ["src"]\n'),
        _check("untouched", "touch untouched-ran", 'scope = ["docs"]\n'),
        _level("diffed", ("changed", "untouched"), trigger="phase-verify"),
    )
    identity = ("-c", "user.name=t", "-c", "user.email=t@t")
    git.text("add", "orchestra.toml")
    git.text(*identity, "commit", "-qm", "base")
    base = git.head()
    assert base
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("", encoding="utf-8")
    git.text("add", "src/a.py")
    git.text(*identity, "commit", "-qm", "change")
    code, doc, err = _run(
        ["levels", "run", "--cwd", str(tmp_path), "--level", "diffed", "--base", base], capsys
    )
    assert code == 0, err
    assert doc.get("level") == "diffed"
    assert _statuses(doc) == {"changed": "pass", "untouched": "skip"}
    assert (tmp_path / "seen").read_text(encoding="utf-8") == "src/a.py\n"


@pytest.mark.parametrize("gate", ["block", "advise"])
def test_level_awaiting_input_is_never_ok(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], gate: str
) -> None:
    _catalog(
        tmp_path,
        _check("mine", "true"),
        REVIEW,
        _level("manual", ("mine", "review"), extra=f'gate = "{gate}"'),
    )
    code, doc, err = _level_run(tmp_path, "manual", capsys)
    assert code == 1, err
    assert doc["ok"] is False
    assert _statuses(doc) == {"mine": "pass", "review": "awaiting-input"}


@pytest.mark.parametrize("trigger", ["spec-approve", "design-approve", "plan-approve"])
def test_record_check_level_is_refused_without_its_phase_records(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], trigger: str
) -> None:
    _catalog(
        tmp_path,
        _check("mine", "touch ran"),
        ANALYZE,
        _level("approval", ("mine", "analyze"), trigger=trigger, extra='gate = "advise"'),
    )
    code, doc, err = _level_run(tmp_path, "approval", capsys)
    _assert_refused(code, doc, err, "analyze", "phase")
    assert not (tmp_path / "ran").exists()


@pytest.mark.parametrize(
    ("trigger", "extra"), [("edit", ""), ("land", ""), ("land", 'scope = ["src"]\n')]
)
def test_level_without_files_for_a_files_command_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], trigger: str, extra: str
) -> None:
    _catalog(
        tmp_path,
        _check("narrow", "touch ran {files}", extra),
        _level("filed", ("narrow",), trigger=trigger, extra='gate = "advise"'),
    )
    code, doc, err = _level_run(tmp_path, "filed", capsys)
    _assert_refused(code, doc, err, "narrow", "{files}")
    assert not (tmp_path / "ran").exists()


def _quarantined_repo(root: Path, keys: Path) -> None:
    make_project(root)
    _catalog(root, _check("bad", "exit 1"), _level("first", ("bad",)))
    git = Git(root)
    git.text("add", "orchestra.toml")
    git.text("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "catalog")
    key = temporary_key(keys)
    trust(root, key)
    payload: JsonObject = {
        "check": "bad",
        "reason": "upstream outage",
        "approver": "ada",
        "expires": "2999-01-01",
        "signed_by": "ada",
    }
    write_quarantine(open_store(root), "bad", signed(payload, key))


def test_level_applies_quarantine_from_the_store_and_writes_no_record(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    _quarantined_repo(root, tmp_path / "keys")
    before = open_store(root).list("tuner:check-run")
    code, doc, err = _level_run(root, "first", capsys, "--store", str(root))
    assert code == 0, err
    assert doc.get("level") == "first"
    assert _gates(doc) == {"bad": "advise"}
    assert _statuses(doc) == {"bad": "fail"}
    assert open_store(root).list("tuner:check-run") == before == []


def test_level_without_a_store_applies_no_quarantine(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _catalog(tmp_path, _check("bad", "exit 1"), _level("first", ("bad",)))
    code, doc, err = _level_run(tmp_path, "first", capsys)
    assert code == 1, err
    assert doc.get("level") == "first"
    assert _gates(doc) == {"bad": "block"}
    assert not (tmp_path / ".canon").exists()

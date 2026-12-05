from __future__ import annotations

import os
import pty
import select
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from canon_support import create, make_project
from close_store_support import project_holding
from conductor_support import PHASE as GATE_PHASE
from conductor_support import Cli, Phase, seed
from quarantine_support import signed, temporary_key, trust
from test_approve_gate import (
    EFFORT,
    STAGES,
    Check,
    _configure,
    _ready,
    _results,
    _review,
    _reviewed,
    _seed,
)
from test_approve_gate import PHASE as APPROVE_PHASE
from test_close_batch_levels import PHASE as CLOSE_PHASE
from test_close_batch_levels import REQUEST, WORK_ITEM, _repo
from test_gate_check_terms import _check_run, _terms
from test_gate_check_terms import _config as _gate_catalog
from test_land_levels import _configure as _configure_land
from test_land_sequence import FakeGh, land_through
from test_levels_cli import _run, _wait_done

from orchestra.canon.project import Project, open_store
from orchestra.canon.project_config import load_project_config
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.tasks.close import close_batch
from orchestra.conductor.tasks.close.task_close import CloseRefused
from orchestra.score.workflow.workflow_reviews import WorkflowReviewError
from orchestra.tools import Git
from orchestra.tuner.catalog import select_checks
from orchestra.tuner.evidence.quarantine import QUARANTINE_TYPE, active_quarantines

LINT = "lint"
TYPES = "types"
SOFT = "soft"
APPROVER = "ada"
REASON = "upstream outage"
FUTURE = "2999-01-01"
PAST = "2000-01-01"
DAY = date(2030, 6, 15)
TERMINAL_SECONDS = 60


def _today() -> date:
    return datetime.now(timezone.utc).date()


@pytest.fixture(autouse=True)
def _unpinned_store(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CANON_STORE", "ORCHESTRA_STORE", "SSH_AUTH_SOCK"):
        monkeypatch.delenv(name, raising=False)


def _payload(check_id: str, until: str = FUTURE, /, **changed: object) -> JsonObject:
    payload: JsonObject = {
        "check": check_id,
        "reason": REASON,
        "approver": APPROVER,
        "expires": until,
        "signed_by": APPROVER,
    }
    for key, value in changed.items():
        assert value is None or isinstance(value, (str, int))
        if value is None:
            del payload[key]
        else:
            payload[key] = value
    return payload


def _held(payload: JsonObject, *, state: str = "active", kind: str = QUARANTINE_TYPE) -> Record:
    return {
        "id": f"rec-{payload.get('check')}",
        "record_type": kind,
        "subject": str(payload.get("check")),
        "payload": payload,
        "lifecycle_state": state,
        "relationships": {},
        "revision": "sha256:test",
        "recorded_at": "2026-01-01T00:00:00+00:00",
        "body": "",
    }


@pytest.fixture()
def key(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return temporary_key(tmp_path_factory.mktemp("keys"))


def _stored(
    project: Project, key: Path, check: str, expires: str = FUTURE, **changed: object
) -> Record:
    payload = signed(_payload(check, expires, **changed), key)
    return create(project, QUARANTINE_TYPE, check, payload)


def _lapse(project: Project, key: Path, held: Record) -> None:
    project.supersede(held["id"], payload=signed(_payload(held["subject"], PAST), key))


def _catalog(trigger: str = "land") -> str:
    checks = ((LINT, "exit 1", "block"), (TYPES, "exit 1", "block"), (SOFT, "true", "advise"))
    text = '[verify.unit]\nrunner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]\n'
    for check_id, command, gate in checks:
        text += f'\n[checks.{check_id}]\nkind = "static"\ncommand = "{command}"\ngate = "{gate}"\n'
    return (
        text
        + f'\n[levels.first]\ntrigger = "{trigger}"\nbudget = 60\n'
        + f'checks = ["{LINT}", "{TYPES}", "{SOFT}"]\n'
        + f'\n[levels.second]\ntrigger = "{trigger}"\nbudget = 60\nchecks = ["{LINT}"]\n'
    )


def _commit_catalog(root: Path, text: str) -> None:
    (root / "orchestra.toml").write_text(text, encoding="utf-8")
    git = Git(root)
    git.text("add", "orchestra.toml")
    git.text(
        "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "c"
    )


@pytest.fixture()
def repo(tmp_path: Path, key: Path) -> Path:
    root = tmp_path / "repo"
    make_project(root)
    _commit_catalog(root, _catalog())
    trust(root, key)
    return root


def _levels_run(root: Path, capsys, store: Path | None = None) -> tuple[int, dict[str, str]]:
    argv = ["levels", "run", "--cwd", str(root), "--store", str(store or root), "--trigger", "land"]
    code, doc, err = _run(argv, capsys)
    assert "results" in doc, err
    return code, {item["check_id"]: item["gate"] for item in doc["results"]}


@dataclass(frozen=True)
class Session:
    code: int
    screen: str
    err: str


def _read_until_exit(process: subprocess.Popen[bytes], descriptors: list[int]) -> dict[int, str]:
    seen = {descriptor: bytearray() for descriptor in descriptors}
    waiting = list(descriptors)
    deadline = time.monotonic() + TERMINAL_SECONDS
    while waiting:
        if time.monotonic() > deadline:
            process.kill()
            pytest.fail("the command did not finish on the terminal")
        for descriptor in select.select(waiting, [], [], 0.1)[0]:
            try:
                chunk = os.read(descriptor, 4096)
            except OSError:
                chunk = b""
            if chunk:
                seen[descriptor] += chunk
            else:
                waiting.remove(descriptor)
    process.wait(TERMINAL_SECONDS)
    return {key: value.decode("utf-8", errors="replace") for key, value in seen.items()}


def _on_terminal(
    root: Path,
    argv: list[str],
    typed: str,
    *,
    stdin_terminal: bool = True,
    stdout_terminal: bool = True,
) -> Session:
    leader, follower = pty.openpty()
    try:
        try:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    "from orchestra.cli import main; raise SystemExit(main())",
                    *argv,
                ],
                cwd=root,
                stdin=follower if stdin_terminal else subprocess.PIPE,
                stdout=follower if stdout_terminal else subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        finally:
            os.close(follower)
        if process.stdin is None:
            os.write(leader, typed.encode())
        else:
            process.stdin.write(typed.encode())
            process.stdin.close()
        assert process.stderr is not None
        errors = process.stderr.fileno()
        screen = leader if process.stdout is None else process.stdout.fileno()
        watched = list(dict.fromkeys([leader, screen, errors]))
        seen = _read_until_exit(process, watched)
        process.stderr.close()
        if process.stdout is not None:
            process.stdout.close()
        return Session(process.returncode, seen[screen], seen[errors])
    finally:
        os.close(leader)


def _arguments(root: Path, key: Path, **changed: str) -> list[str]:
    values = {"check": LINT, "reason": REASON, "expires": FUTURE, "approver": APPROVER}
    values["key"] = str(key)
    values.update(changed)
    argv = ["levels", "quarantine", "--cwd", str(root), "--store", str(root)]
    for name, value in values.items():
        argv += [f"--{name}", value]
    return argv


def _quarantines(root: Path) -> list[Record]:
    return open_store(root).list(QUARANTINE_TYPE)


def test_record_command_names_check_reason_approver_expiry_and_signer(
    repo: Path, key: Path
) -> None:
    session = _on_terminal(repo, _arguments(repo, key), f"{LINT}\n")

    assert session.code == 0, session.err + session.screen
    assert '"levels-quarantine"' in session.screen
    (held,) = _quarantines(repo)
    assert held["subject"] == LINT
    assert held["lifecycle_state"] == "active"
    assert held["payload"] == signed(_payload(LINT), key)


def test_record_command_accepts_an_expiry_of_the_current_utc_date(repo: Path, key: Path) -> None:
    today = _today().isoformat()

    session = _on_terminal(repo, _arguments(repo, key, expires=today), f"{LINT}\n")

    assert session.code == 0, session.err + session.screen
    assert [held["payload"]["expires"] for held in _quarantines(repo)] == [today]


def test_record_command_renews_a_standing_quarantine(repo: Path, key: Path) -> None:
    for expires in ("2998-01-01", FUTURE):
        session = _on_terminal(repo, _arguments(repo, key, expires=expires), f"{LINT}\n")
        assert session.code == 0, session.err + session.screen

    standing = [held for held in _quarantines(repo) if held["lifecycle_state"] == "active"]
    assert [held["payload"]["expires"] for held in standing] == [FUTURE]
    assert open_store(repo).validate() == []


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("check", "nope", "unknown check: nope"),
        ("reason", "", "--reason must not be empty"),
        ("reason", "   ", "--reason must not be empty"),
        ("approver", "", "--approver must not be empty"),
        ("approver", "  ", "--approver must not be empty"),
        ("expires", "tomorrow", "--expires must be a date as YYYY-MM-DD"),
        ("expires", "2999-1-1", "--expires must be a date as YYYY-MM-DD"),
        ("expires", "29990101", "--expires must be a date as YYYY-MM-DD"),
        ("expires", "2999-02-30", "--expires must be a date as YYYY-MM-DD"),
        ("expires", PAST, "--expires is in the past"),
    ],
    ids=[
        "unknown-check",
        "empty-reason",
        "blank-reason",
        "empty-approver",
        "blank-approver",
        "word-date",
        "short-date",
        "compact-date",
        "impossible-date",
        "past-date",
    ],
)
def test_record_command_refuses_bad_input(
    repo: Path, key: Path, name: str, value: str, message: str
) -> None:
    session = _on_terminal(repo, _arguments(repo, key, **{name: value}), f"{LINT}\n")

    assert session.code != 0
    assert message in session.err
    assert _quarantines(repo) == []


@pytest.mark.parametrize(
    ("stdin_terminal", "stdout_terminal"),
    [(False, True), (True, False), (False, False)],
    ids=["piped-input", "piped-output", "both-piped"],
)
def test_record_command_refuses_without_a_terminal(
    repo: Path, key: Path, stdin_terminal: bool, stdout_terminal: bool
) -> None:
    session = _on_terminal(
        repo,
        _arguments(repo, key),
        f"{LINT}\n",
        stdin_terminal=stdin_terminal,
        stdout_terminal=stdout_terminal,
    )

    assert session.code != 0
    assert "interactive terminal" in session.err
    assert _quarantines(repo) == []


@pytest.mark.parametrize(
    "typed",
    ["yes\n", f"{TYPES}\n", "\n", f" {LINT}\n", "\x04"],
    ids=["word", "other-check", "empty-line", "padded", "end-of-input"],
)
def test_record_command_refuses_unless_the_check_id_is_typed(
    repo: Path, key: Path, typed: str
) -> None:
    session = _on_terminal(repo, _arguments(repo, key), typed)

    assert session.code != 0
    assert "typed text does not match the check id" in session.err
    assert LINT in session.screen
    assert _quarantines(repo) == []


def test_active_quarantine_turns_a_blocking_selection_advisory(repo: Path) -> None:
    config = load_project_config(repo)

    selected = select_checks(config, "land", frozenset({LINT}))

    assert {item.check.id: item.gate for item in selected} == {
        LINT: "advise",
        TYPES: "block",
        SOFT: "advise",
    }


def test_active_quarantine_covers_each_signed_check_with_a_date_ahead(
    repo: Path, key: Path
) -> None:
    held = [
        _held(signed(_payload(LINT), key)),
        _held(signed(_payload(TYPES, DAY.isoformat()), key)),
    ]

    assert active_quarantines(held, DAY, repo) == {LINT, TYPES}


def test_active_quarantine_lets_levels_run_pass_with_that_check_advisory(
    repo: Path, key: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _levels_run(repo, capsys)[0] == 1
    project = open_store(repo)
    _stored(project, key, LINT)
    _stored(project, key, TYPES)

    code, gates = _levels_run(repo, capsys)

    assert code == 0
    assert gates == {LINT: "advise", TYPES: "advise", SOFT: "advise"}


@pytest.mark.parametrize("damage", ["missing", "corrupt"])
def test_active_quarantine_is_dropped_when_the_store_cannot_be_read(
    repo: Path, key: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], damage: str
) -> None:
    project = open_store(repo)
    _stored(project, key, LINT)
    _stored(project, key, TYPES)
    assert _levels_run(repo, capsys)[0] == 0
    store = repo
    if damage == "missing":
        store = tmp_path / "no-store"
        store.mkdir()
    else:
        database = repo / ".canon" / "canon.db"
        for extra in database.parent.glob("canon.db-*"):
            extra.unlink()
        database.write_bytes(b"not a database" * 200)

    code, gates = _levels_run(repo, capsys, store)

    assert code == 1
    assert gates[LINT] == gates[TYPES] == "block"


def test_active_quarantine_reaches_the_detached_worker_and_collect(
    tmp_path: Path, key: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = tmp_path / "store"
    project = _seed(store)
    _stored(project, key, LINT)
    _stored(project, key, TYPES)
    code_root = tmp_path / "code"
    code_root.mkdir()
    Git(code_root).text("init", "-q")
    (code_root / ".gitignore").write_text(".suite/\n", encoding="utf-8")
    _commit_catalog(code_root, _catalog())
    trust(code_root, key)
    where = ["--cwd", str(code_root)]
    argv = ["levels", "start", *where, "--store", str(store), "--trigger", "land"]
    code, started, err = _run(argv, capsys)
    assert code == 0, err

    finished = _wait_done(code_root, started["run_id"], capsys)
    assert {item["check_id"]: item["gate"] for item in finished["results"]} == {
        LINT: "advise",
        TYPES: "advise",
        SOFT: "advise",
    }
    code, doc, err = _run(
        [
            "levels",
            "collect",
            *where,
            "--run-id",
            started["run_id"],
            "--store",
            str(store),
            "--phase",
            APPROVE_PHASE,
            "--effort",
            EFFORT,
        ],
        capsys,
    )
    assert code == 0, err
    assert doc["ok"] is True


def _refusal_of(action: Callable[[], object]) -> str | None:
    try:
        action()
    except (WorkflowReviewError, CloseRefused) as refused:
        return str(refused)
    return None


def test_active_quarantine_lets_the_approve_review_pass(tmp_path: Path, key: Path) -> None:
    stage = STAGES[0]
    project = _ready(tmp_path, stage)
    _configure(tmp_path, stage.trigger, Check("one", exit_code=1))
    trust(tmp_path, key)
    _stored(project, key, "one")

    assert _refusal_of(lambda: _review(project, stage.step)) is None

    assert _reviewed(project, stage.step)
    assert _results(project) == {"one": "fail"}


def test_active_quarantine_lets_task_close_proceed(tmp_path: Path, key: Path) -> None:
    root = _repo(tmp_path, {"bad-check": ("exit 3", "block")})
    trust(root, key)
    project = project_holding([CLOSE_PHASE, WORK_ITEM])
    _stored(project, key, "bad-check")
    ops: list[JsonObject] = []

    refusal = _refusal_of(lambda: ops.extend(close_batch.build_batch(REQUEST, project, cwd=root)))

    assert refusal is None
    assert ops[-1]["type"] == "score:work-item"


def test_active_quarantine_lets_land_checks_proceed(
    store: Path, cli: Cli, key: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    phase = seed(store, cli)
    trust(phase.repo, key)
    _configure_land(phase, {"gate-lint": ("exit 3", "block")})
    phase.create(QUARANTINE_TYPE, "gate-lint", signed(_payload("gate-lint"), key))
    gh = FakeGh()

    result = land_through(phase, gh)

    assert result.result == "success", capsys.readouterr().err
    assert len(gh.pushed) == 1
    assert "gate-lint (advisory)" in capsys.readouterr().err


def _land_in_store(phase: Phase) -> None:
    project = open_store(phase.store)
    record = project.resolve("score:phase", GATE_PHASE)
    body = str(record.get("body")).replace(str(phase.repo), str(phase.store))
    project.update(record["id"], record_type="score:phase", body=body)


def test_active_quarantine_drops_the_phase_gate_term(
    store: Path, cli: Cli, tmp_path: Path, key: Path
) -> None:
    phase = seed(store, cli)
    trust(phase.store, key)
    _land_in_store(phase)
    config = _gate_catalog(tmp_path)
    assert "check-at-head:test-canon" in _terms(phase, config)
    phase.create(QUARANTINE_TYPE, "test-canon", signed(_payload("test-canon"), key))

    terms = _terms(phase, config)

    assert "check-at-head:test-canon" not in terms
    assert "check-at-head:test-tuner" in terms
    assert "check-catalog" not in terms


def test_expired_quarantine_holds_through_its_date_and_not_after(repo: Path, key: Path) -> None:
    held = [_held(signed(_payload(LINT, DAY.isoformat()), key))]

    assert active_quarantines(held, DAY, repo) == {LINT}
    assert active_quarantines(held, DAY + timedelta(days=1), repo) == frozenset()


def test_expired_quarantine_restores_the_levels_run_gate(
    repo: Path, key: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = open_store(repo)
    _stored(project, key, TYPES)
    _stored(project, key, SOFT, PAST)
    held = _stored(project, key, LINT)
    assert _levels_run(repo, capsys)[0] == 0
    _lapse(project, key, held)

    code, gates = _levels_run(repo, capsys)

    assert code == 1
    assert gates == {LINT: "block", TYPES: "advise", SOFT: "advise"}


@pytest.fixture()
def skewed_local_date(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    ahead = datetime.now(timezone.utc).hour >= 12
    monkeypatch.setenv("TZ", "Etc/GMT-14" if ahead else "Etc/GMT+12")
    time.tzset()
    assert date.today() != _today()
    yield
    monkeypatch.undo()
    time.tzset()


def test_expired_quarantine_is_judged_by_the_utc_date(
    repo: Path, key: Path, capsys: pytest.CaptureFixture[str], skewed_local_date: None
) -> None:
    project = open_store(repo)
    _stored(project, key, LINT, _today().isoformat())
    _stored(project, key, TYPES, (_today() - timedelta(days=1)).isoformat())

    _code, gates = _levels_run(repo, capsys)

    assert gates == {LINT: "advise", TYPES: "block", SOFT: "advise"}


def test_expired_quarantine_restores_the_phase_gate_over_an_earlier_run(
    store: Path, cli: Cli, tmp_path: Path, key: Path
) -> None:
    phase = seed(store, cli)
    trust(phase.store, key)
    _land_in_store(phase)
    config = _gate_catalog(tmp_path)
    held = _stored(open_store(phase.store), key, "test-canon")
    _check_run(phase, "test-canon", "fail")
    assert "check-at-head:test-canon" not in _terms(phase, config)
    _lapse(open_store(phase.store), key, held)

    term = _terms(phase, config)["check-at-head:test-canon"]

    assert not term.holds
    assert "is fail" in term.detail


def test_expired_quarantine_blocks_collect_of_a_run_made_before_the_lapse(
    tmp_path: Path, key: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    project = _seed(root)
    (root / ".gitignore").write_text(".suite/\n", encoding="utf-8")
    _commit_catalog(root, _catalog())
    trust(root, key)
    _stored(project, key, TYPES)
    held = _stored(project, key, LINT)
    where = ["--cwd", str(root)]
    code, started, err = _run(["levels", "start", *where, "--trigger", "land"], capsys)
    assert code == 0, err
    finished = _wait_done(root, started["run_id"], capsys)
    assert {item["gate"] for item in finished["results"]} == {"advise"}
    _lapse(project, key, held)

    code, doc, err = _run(
        [
            "levels",
            "collect",
            *where,
            "--run-id",
            started["run_id"],
            "--phase",
            APPROVE_PHASE,
            "--effort",
            EFFORT,
        ],
        capsys,
    )

    assert code == 1, err
    assert doc["ok"] is False
    assert {item["check_id"]: item["gate"] for item in doc["results"]}[LINT] == "block"


@pytest.mark.parametrize(
    "held",
    [
        _held(_payload(LINT, signed_by="")),
        _held(_payload(LINT, signed_by=None)),
        _held(_payload(LINT, signed_by="mallory")),
        _held(_payload(LINT, signed_by=f"{APPROVER} ")),
        _held(_payload(LINT, approver="", signed_by="")),
        _held(_payload(LINT, approver="  ", signed_by="  ")),
        _held(_payload(LINT, approver=None)),
        _held(_payload(LINT, approver=7, signed_by=7)),
        _held(_payload(LINT, reason="")),
        _held(_payload(LINT, reason="  ")),
        _held(_payload(LINT, reason=None)),
        _held(_payload(LINT, check=None)),
        _held(_payload(LINT, check=7)),
        _held(_payload(LINT, expires=None)),
        _held(_payload(LINT, expires=29990101)),
        _held(_payload(LINT, "")),
        _held(_payload(LINT, "never")),
        _held(_payload(LINT, "2999-1-1")),
        _held(_payload(LINT, "29990101")),
        _held(_payload(LINT, "2999-02-30")),
        _held(_payload(LINT, "2999-01-01T00:00:00")),
        _held(_payload(LINT, "2999-01-01\n")),
        _held(_payload(LINT), state="superseded"),
        _held(_payload(LINT), kind="tuner:finding"),
    ],
    ids=[
        "empty-signer",
        "no-signer",
        "other-signer",
        "padded-signer",
        "empty-approver",
        "blank-approver",
        "no-approver",
        "number-approver",
        "empty-reason",
        "blank-reason",
        "no-reason",
        "no-check",
        "number-check",
        "no-date",
        "number-date",
        "empty-date",
        "word-date",
        "short-date",
        "compact-date",
        "impossible-date",
        "date-with-time",
        "date-with-newline",
        "superseded",
        "other-type",
    ],
)
def test_unsigned_or_malformed_quarantine_never_takes_effect(
    repo: Path, key: Path, held: Record
) -> None:
    forged: Record = {**held, "payload": signed(held["payload"], key)}
    control = _held(signed(_payload(TYPES), key))

    assert active_quarantines([forged, control], DAY, repo) == {TYPES}


@pytest.mark.parametrize("signer", ["", "mallory"], ids=["empty-signer", "other-signer"])
def test_unsigned_quarantine_leaves_levels_run_blocking(
    repo: Path, key: Path, capsys: pytest.CaptureFixture[str], signer: str
) -> None:
    project = open_store(repo)
    _stored(project, key, TYPES)
    _stored(project, key, LINT, signed_by=signer)

    code, gates = _levels_run(repo, capsys)

    assert code == 1
    assert gates == {LINT: "block", TYPES: "advise", SOFT: "advise"}


def test_unsigned_quarantine_keeps_the_phase_gate_term(
    store: Path, cli: Cli, tmp_path: Path, key: Path
) -> None:
    phase = seed(store, cli)
    trust(phase.store, key)
    _land_in_store(phase)
    config = _gate_catalog(tmp_path)
    phase.create(QUARANTINE_TYPE, "test-canon", signed(_payload("test-canon"), key))
    phase.create(QUARANTINE_TYPE, "test-tuner", signed(_payload("test-tuner", signed_by=""), key))

    terms = _terms(phase, config)

    assert "check-at-head:test-canon" not in terms
    assert "check-at-head:test-tuner" in terms

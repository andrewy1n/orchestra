from __future__ import annotations

import contextlib
import json
import os
import pty
import select
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest
from canon_support import create, make_project
from close_store_support import project_holding
from conductor_support import PHASE as GATE_PHASE
from conductor_support import Cli, seed
from test_approve_gate import STAGES, Check, _configure, _ready, _review, _reviewed
from test_close_batch_levels import PHASE as CLOSE_PHASE
from test_close_batch_levels import REQUEST, WORK_ITEM, _repo
from test_gate_check_terms import _config as _gate_catalog
from test_gate_check_terms import _terms
from test_land_levels import _configure as _configure_land
from test_land_sequence import FakeGh, land_through
from test_levels_cli import _run, _wait_done
from test_quarantine import (
    APPROVE_PHASE,
    EFFORT,
    FUTURE,
    LINT,
    PAST,
    REASON,
    SOFT,
    TYPES,
    _catalog,
    _commit_catalog,
    _levels_run,
    _payload,
    _seed,
)

from orchestra.canon.project import Project, open_store
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.tasks.close import close_batch
from orchestra.conductor.tasks.close.task_close import CloseRefused
from orchestra.conductor.verification.levels.quarantine import read_quarantined
from orchestra.score.workflow.workflow_reviews import WorkflowReviewError
from orchestra.tools import Git
from orchestra.tuner.evidence.quarantine import QUARANTINE_TYPE

NAMESPACE = "tuner-quarantine"
SIGNED_FIELDS = ("check", "reason", "approver", "expires", "signed_by")
SIGNERS = ".tuner/allowed_signers"
HUMAN = "ada"
OTHER = "bob"
PASSPHRASE = "correct horse battery"
OTHER_NAMESPACES = "tuner-amendment,orchestra-plugin-evidence"
TERMINAL_SECONDS = 60
IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@t")
ORCHESTRA = (
    "import fcntl, termios; fcntl.ioctl(0, termios.TIOCSCTTY, 0); "
    "from orchestra.cli import main; raise SystemExit(main())"
)


@pytest.fixture(autouse=True)
def _isolated_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "CANON_STORE",
        "ORCHESTRA_STORE",
        "ORCHESTRA_SIGNING_KEY",
        "SSH_AUTH_SOCK",
        "SSH_AGENT_PID",
        "SSH_ASKPASS",
        "DISPLAY",
        "WAYLAND_DISPLAY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SSH_ASKPASS_REQUIRE", "never")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))


@dataclass(frozen=True)
class Key:
    private: Path
    public: str


def _key(directory: Path, name: str, passphrase: str = "") -> Key:
    directory.mkdir(parents=True, exist_ok=True)
    private = directory / name
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", passphrase, "-C", name, "-f", str(private)],
        check=True,
        capture_output=True,
    )
    kind, blob = private.with_suffix(".pub").read_text(encoding="utf-8").split()[:2]
    return Key(private, f"{kind} {blob}")


@pytest.fixture()
def human(tmp_path: Path) -> Key:
    return _key(tmp_path / "keys", "human")


@pytest.fixture()
def attacker(tmp_path: Path) -> Key:
    return _key(tmp_path / "keys", "attacker")


def _line(key: Key, principals: str = HUMAN, options: str = f'namespaces="{NAMESPACE}"') -> str:
    return " ".join(part for part in (principals, options, key.public) if part)


def _canonical(payload: JsonObject) -> bytes:
    body = {name: payload[name] for name in SIGNED_FIELDS}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _signature(payload: JsonObject, key: Key, namespace: str = NAMESPACE) -> str:
    done = subprocess.run(
        ["ssh-keygen", "-Y", "sign", "-f", str(key.private), "-n", namespace],
        input=_canonical(payload),
        check=True,
        capture_output=True,
    )
    return done.stdout.decode("utf-8")


def _signed(
    key: Key, check: str, expires: str = FUTURE, namespace: str = NAMESPACE, /, **changed: object
) -> JsonObject:
    payload = _payload(check, expires, **changed)
    return {**payload, "signature": _signature(payload, key, namespace)}


def _hold(project: Project, payload: JsonObject) -> Record:
    return create(project, QUARANTINE_TYPE, str(payload["check"]), payload)


def _commit_signers(root: Path, *lines: str) -> str:
    path = root / SIGNERS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    git = Git(root)
    git.text("add", "-f", SIGNERS)
    git.text(*IDENTITY, "commit", "-q", "--allow-empty", "-m", "signers")
    return git.head()


def _trust(root: Path, *lines: str) -> str:
    revision = _commit_signers(root, *lines)
    Git(root).text("update-ref", "refs/heads/main", revision)
    return revision


def _fresh_repo(root: Path, branch: str = "main") -> Path:
    make_project(root)
    Git(root).text("symbolic-ref", "HEAD", f"refs/heads/{branch}")
    (root / ".gitignore").write_text(".suite/\n", encoding="utf-8")
    Git(root).text("add", ".gitignore")
    _commit_catalog(root, _catalog())
    return root


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    return _fresh_repo(tmp_path / "repo")


def _applied(root: Path) -> frozenset[str]:
    return read_quarantined(root, root)


def _assert_only_the_control_applies(root: Path, human: Key, forged: JsonObject) -> None:
    project = open_store(root)
    _hold(project, _signed(human, TYPES))
    _hold(project, forged)

    assert _applied(root) == {TYPES}


def test_good_signature_takes_effect_and_the_unsigned_record_does_not(
    repo: Path, human: Key, capsys: pytest.CaptureFixture[str]
) -> None:
    _trust(repo, _line(human))
    project = open_store(repo)
    _hold(project, _signed(human, LINT, reason="panne en amont — réseau"))
    _hold(project, _signed(human, SOFT))
    _hold(project, _payload(TYPES))

    code, gates = _levels_run(repo, capsys)

    assert code == 1
    assert gates == {LINT: "advise", TYPES: "block", SOFT: "advise"}
    assert _applied(repo) == {LINT, SOFT}


@pytest.mark.parametrize(
    ("principals", "options"),
    [
        (HUMAN, f'namespaces="{OTHER_NAMESPACES},{NAMESPACE}"'),
        (f"{OTHER},{HUMAN}", f'namespaces="{NAMESPACE}"'),
    ],
    ids=["several-namespaces", "several-principals"],
)
def test_good_signature_against_a_listing_line_takes_effect(
    repo: Path, human: Key, principals: str, options: str
) -> None:
    _trust(repo, "# humans", "", _line(human, principals, options))
    project = open_store(repo)
    _hold(project, _signed(human, LINT))
    _hold(project, _payload(TYPES))

    assert _applied(repo) == {LINT}


@pytest.mark.parametrize(
    "changed",
    [
        {},
        {"signature": ""},
        {"signature": "not a signature"},
        {"signature": "-----BEGIN SSH SIGNATURE-----\nAAAA\n-----END SSH SIGNATURE-----\n"},
    ],
    ids=["no-signature", "empty-signature", "word-signature", "hollow-signature"],
)
def test_unsigned_record_never_takes_effect(
    repo: Path, human: Key, changed: dict[str, str]
) -> None:
    _trust(repo, _line(human))

    _assert_only_the_control_applies(repo, human, {**_payload(LINT), **changed})


def test_signature_in_another_namespace_never_takes_effect(repo: Path, human: Key) -> None:
    _trust(repo, _line(human, options=f'namespaces="tuner-check,{NAMESPACE}"'))

    _assert_only_the_control_applies(repo, human, _signed(human, LINT, FUTURE, "tuner-check"))


def test_signature_by_a_key_not_listed_never_takes_effect(
    repo: Path, human: Key, attacker: Key
) -> None:
    _trust(repo, _line(human))

    _assert_only_the_control_applies(repo, human, _signed(attacker, LINT))


@pytest.mark.parametrize(
    "options",
    [
        "",
        f'namespaces="{OTHER_NAMESPACES}"',
        'namespaces="*"',
        'namespaces="tuner-*"',
        'namespaces="tuner-quarantin?"',
        'valid-after="20000101"',
        f'namespaces="{NAMESPACE}",valid-before="20000101"',
    ],
    ids=[
        "no-namespaces-option",
        "other-namespaces",
        "any-namespace",
        "namespace-prefix-pattern",
        "namespace-single-pattern",
        "other-option-only",
        "expired-line",
    ],
)
def test_listed_key_without_the_quarantine_namespace_never_takes_effect(
    repo: Path, human: Key, attacker: Key, options: str
) -> None:
    _trust(repo, _line(human), _line(attacker, options=options))

    _assert_only_the_control_applies(repo, human, _signed(attacker, LINT))


@pytest.mark.parametrize(
    "template",
    [
        '{principal} {key} namespaces="tuner-quarantine"',
        '# {principal} namespaces="tuner-quarantine" {key}',
        '{principal} namespaces="tuner-amendment" {key} namespaces="tuner-quarantine"',
    ],
    ids=["option-text-in-key-comment", "commented-line", "other-option-with-comment"],
)
def test_namespace_text_outside_the_option_never_takes_effect(
    repo: Path, human: Key, attacker: Key, template: str
) -> None:
    _trust(repo, _line(human), template.format(principal=HUMAN, key=attacker.public))

    _assert_only_the_control_applies(repo, human, _signed(attacker, LINT))


@pytest.mark.parametrize("approver", [OTHER, "*", "ad?"], ids=["other", "any", "pattern"])
def test_principal_different_from_the_approver_never_takes_effect(
    repo: Path, human: Key, approver: str
) -> None:
    _trust(repo, _line(human))

    _assert_only_the_control_applies(
        repo, human, _signed(human, LINT, approver=approver, signed_by=approver)
    )


def test_trusted_key_of_another_principal_never_signs_for_the_approver(
    repo: Path, human: Key, attacker: Key
) -> None:
    _trust(repo, _line(human), _line(attacker, OTHER))

    _assert_only_the_control_applies(repo, human, _signed(attacker, LINT))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("check", LINT),
        ("reason", "another reason"),
        ("expires", "2999-12-31"),
        ("approver", OTHER),
        ("signed_by", HUMAN),
    ],
)
def test_record_altered_after_signing_never_takes_effect(
    repo: Path, human: Key, field: str, value: str
) -> None:
    _trust(repo, _line(human, f"{HUMAN},{OTHER}"))
    if field == "check":
        forged = {**_signed(human, SOFT), "check": value}
    elif field == "approver":
        forged = {**_signed(human, LINT), "approver": value, "signed_by": value}
    elif field == "signed_by":
        forged = {**_signed(human, LINT, signed_by="mallory"), "signed_by": value}
    else:
        forged = {**_signed(human, LINT), field: value}

    _assert_only_the_control_applies(repo, human, forged)


def test_superseding_a_signed_record_with_a_later_expiry_drops_it(repo: Path, human: Key) -> None:
    _trust(repo, _line(human))
    project = open_store(repo)
    held = _hold(project, _signed(human, LINT))
    _hold(project, _signed(human, TYPES))
    assert _applied(repo) == {LINT, TYPES}

    project.supersede(held["id"], payload={**held["payload"], "expires": "2999-12-31"})

    assert _applied(repo) == {TYPES}


def test_validly_signed_but_expired_record_stays_expired(repo: Path, human: Key) -> None:
    _trust(repo, _line(human))
    project = open_store(repo)
    _hold(project, _signed(human, TYPES))
    _hold(project, _signed(human, LINT, PAST))
    _hold(project, _payload(SOFT))

    assert _applied(repo) == {TYPES}


@pytest.mark.parametrize("where", ["unstaged", "staged", "current-branch"])
def test_signer_outside_the_default_branch_is_not_trusted(
    repo: Path, human: Key, attacker: Key, where: str
) -> None:
    _trust(repo, _line(human))
    lines = (_line(human), _line(attacker))
    if where == "current-branch":
        Git(repo).text("checkout", "-qb", "work")
        _commit_signers(repo, *lines)
    else:
        (repo / SIGNERS).write_text("\n".join(lines) + "\n", encoding="utf-8")
        if where == "staged":
            Git(repo).text("add", "-f", SIGNERS)

    _assert_only_the_control_applies(repo, human, _signed(attacker, LINT))


def test_trusted_file_is_read_from_the_default_branch_after_the_working_tree_drops_it(
    repo: Path, human: Key
) -> None:
    _trust(repo, _line(human))
    (repo / SIGNERS).unlink()
    project = open_store(repo)
    _hold(project, _signed(human, LINT))
    _hold(project, _payload(TYPES))

    assert _applied(repo) == {LINT}


@pytest.mark.parametrize("state", ["trunk-branch", "tag-named-main", "no-file", "uncommitted"])
def test_missing_default_branch_or_file_applies_no_quarantine(
    tmp_path: Path, human: Key, state: str
) -> None:
    root = _fresh_repo(tmp_path / "repo", "main" if state == "no-file" else "trunk")
    if state == "uncommitted":
        path = root / SIGNERS
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_line(human) + "\n", encoding="utf-8")
        Git(root).text("update-ref", "refs/heads/main", Git(root).head())
    elif state != "no-file":
        revision = _commit_signers(root, _line(human))
        if state == "tag-named-main":
            Git(root).text("tag", "main", revision)
            Git(root).text("tag", "refs/heads/main", revision)
    _hold(open_store(root), _signed(human, LINT))

    assert _applied(root) == frozenset()

    _trust(root, _line(human))
    assert _applied(root) == {LINT}


def test_code_root_without_a_repository_applies_no_quarantine(
    repo: Path, tmp_path: Path, human: Key
) -> None:
    _trust(repo, _line(human))
    _hold(open_store(repo), _signed(human, LINT))
    bare = tmp_path / "not-a-repository"
    bare.mkdir()
    assert _applied(repo) == {LINT}

    assert read_quarantined(bare, repo) == frozenset()


@pytest.mark.parametrize(
    "decoy",
    [
        ("branch", "refs/remotes/origin/HEAD"),
        ("tag", "refs/remotes/origin/HEAD"),
        ("branch", "refs/remotes/origin/main"),
        ("tag", "refs/remotes/origin/main"),
    ],
    ids=["branch-as-origin-head", "tag-as-origin-head", "branch-as-origin", "tag-as-origin"],
)
def test_branch_or_tag_named_like_a_remote_ref_is_not_the_default_branch(
    repo: Path, human: Key, attacker: Key, decoy: tuple[str, str]
) -> None:
    _trust(repo, _line(human))
    Git(repo).text("checkout", "-qb", "work")
    revision = _commit_signers(repo, _line(human), _line(attacker))
    Git(repo).text(decoy[0], decoy[1], revision)

    _assert_only_the_control_applies(repo, human, _signed(attacker, LINT))


def test_replace_ref_never_swaps_the_trusted_file(repo: Path, human: Key, attacker: Key) -> None:
    trusted = _trust(repo, _line(human))
    Git(repo).text("checkout", "-qb", "work")
    swapped = _commit_signers(repo, _line(human), _line(attacker))
    Git(repo).text("replace", trusted, swapped)

    _assert_only_the_control_applies(repo, human, _signed(attacker, LINT))


@pytest.mark.parametrize(
    ("refs", "trusted_ref"),
    [
        (("origin/HEAD", "origin/main", "main"), "origin/HEAD"),
        (("origin/main", "main"), "origin/main"),
        (("main",), "main"),
    ],
    ids=["origin-head-first", "origin-main-second", "local-main-last"],
)
@pytest.mark.parametrize("listed", [True, False], ids=["listed-there", "listed-only-lower"])
def test_default_branch_is_the_first_ref_that_exists(
    repo: Path, human: Key, attacker: Key, refs: tuple[str, ...], trusted_ref: str, listed: bool
) -> None:
    git = Git(repo)
    git.text("checkout", "-qb", "work")
    with_key = _commit_signers(repo, _line(human), _line(attacker))
    without_key = _commit_signers(repo, _line(human))
    for name in refs:
        revision = with_key if (name == trusted_ref) == listed else without_key
        if name == "origin/HEAD":
            git.text("update-ref", "refs/remotes/origin/trunk", revision)
            git.text("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        elif name == "origin/main":
            git.text("update-ref", "refs/remotes/origin/main", revision)
        else:
            git.text("update-ref", "refs/heads/main", revision)
    project = open_store(repo)
    _hold(project, _signed(attacker, LINT))
    _hold(project, _signed(human, TYPES))
    _hold(project, _payload(SOFT))

    assert _applied(repo) == ({LINT, TYPES} if listed else {TYPES})


def test_higher_ref_without_the_file_is_not_skipped(repo: Path, human: Key) -> None:
    git = Git(repo)
    bare = git.head()
    _trust(repo, _line(human))
    git.text("update-ref", "refs/remotes/origin/main", bare)
    _hold(open_store(repo), _signed(human, LINT))

    assert _applied(repo) == frozenset()


@pytest.mark.parametrize(
    "content",
    [b"\xff\xfe\x00garbage\n", b'ada namespaces="tuner-quarantine\n', b""],
    ids=["binary", "unterminated-quote", "empty"],
)
def test_damaged_trusted_file_applies_no_quarantine(repo: Path, human: Key, content: bytes) -> None:
    _trust(repo, _line(human))
    _hold(open_store(repo), _signed(human, LINT))
    assert _applied(repo) == {LINT}
    (repo / SIGNERS).write_bytes(content)
    git = Git(repo)
    git.text("add", "-f", SIGNERS)
    git.text(*IDENTITY, "commit", "-q", "-m", "damage")

    assert _applied(repo) == frozenset()


def test_missing_verifier_applies_no_quarantine(
    repo: Path, tmp_path: Path, human: Key, monkeypatch: pytest.MonkeyPatch
) -> None:
    _trust(repo, _line(human))
    _hold(open_store(repo), _signed(human, LINT))
    assert _applied(repo) == {LINT}
    tools = tmp_path / "tools"
    tools.mkdir()
    located = shutil.which("git")
    assert located is not None
    (tools / "git").symlink_to(located)
    monkeypatch.setenv("PATH", str(tools))

    assert _applied(repo) == frozenset()


def test_worker_and_collect_read_signers_from_the_code_root(
    tmp_path: Path, human: Key, capsys: pytest.CaptureFixture[str]
) -> None:
    store = tmp_path / "store"
    project = _seed(store)
    _hold(project, _signed(human, TYPES))
    _hold(project, _payload(LINT))
    code_root = tmp_path / "code"
    code_root.mkdir()
    Git(code_root).text("init", "-q")
    Git(code_root).text("symbolic-ref", "HEAD", "refs/heads/main")
    (code_root / ".gitignore").write_text(".suite/\n", encoding="utf-8")
    _commit_catalog(code_root, _catalog())
    _trust(code_root, _line(human))
    where = ["--cwd", str(code_root)]
    argv = ["levels", "start", *where, "--store", str(store), "--trigger", "land"]
    code, started, err = _run(argv, capsys)
    assert code == 0, err

    finished = _wait_done(code_root, started["run_id"], capsys)

    assert {item["check_id"]: item["gate"] for item in finished["results"]} == {
        LINT: "block",
        TYPES: "advise",
        SOFT: "advise",
    }
    collect = ["levels", "collect", *where, "--run-id", started["run_id"], "--store", str(store)]
    code, doc, err = _run([*collect, "--phase", APPROVE_PHASE, "--effort", EFFORT], capsys)
    assert code == 1, err
    assert {item["check_id"]: item["gate"] for item in doc["results"]}[TYPES] == "advise"


def test_approve_review_refuses_only_the_unsigned_check(tmp_path: Path, human: Key) -> None:
    stage = STAGES[0]
    root = tmp_path / "repo"
    project = _ready(root, stage)
    _configure(root, stage.trigger, Check("one", exit_code=1), Check("two", exit_code=1))
    _trust(root, _line(human))
    _hold(project, _signed(human, "one"))
    _hold(project, _payload("two"))

    with pytest.raises(WorkflowReviewError) as refused:
        _review(project, stage.step)

    assert "two (" in str(refused.value)
    assert "one (" not in str(refused.value)
    assert not _reviewed(project, stage.step)


def test_task_close_refuses_only_the_unsigned_check(tmp_path: Path, human: Key) -> None:
    root = tmp_path / "code"
    root.mkdir()
    _repo(root, {"signed-check": ("exit 3", "block"), "forged-check": ("exit 3", "block")})
    _trust(root, _line(human))
    project = project_holding([CLOSE_PHASE, WORK_ITEM])
    _hold(project, _signed(human, "signed-check"))
    _hold(project, _payload("forged-check"))

    with pytest.raises(CloseRefused) as refused:
        close_batch.build_batch(REQUEST, project, cwd=root)

    assert "forged-check" in str(refused.value)
    assert "signed-check" not in str(refused.value)


def test_land_refuses_to_push_past_the_unsigned_check(
    store: Path, cli: Cli, human: Key, capsys: pytest.CaptureFixture[str]
) -> None:
    phase = seed(store, cli)
    _trust(phase.repo, _line(human))
    _configure_land(phase, {"gate-lint": ("exit 3", "block"), "gate-types": ("exit 3", "block")})
    project = open_store(phase.store)
    _hold(project, _signed(human, "gate-lint"))
    _hold(project, _payload("gate-types"))
    gh = FakeGh()

    result = land_through(phase, gh)

    assert result.result != "success"
    assert gh.pushed == []
    err = capsys.readouterr().err
    assert "gate-lint (advisory)" in err
    assert "gate-types (blocking)" in err


def test_phase_gate_keeps_the_term_of_the_unsigned_check(
    store: Path, cli: Cli, tmp_path: Path, human: Key
) -> None:
    phase = seed(store, cli)
    config = _gate_catalog(tmp_path)
    _trust(phase.store, _line(human))
    project = open_store(phase.store)
    record = project.resolve("score:phase", GATE_PHASE)
    body = str(record.get("body")).replace(str(phase.repo), str(phase.store))
    project.update(record["id"], record_type="score:phase", body=body)
    _hold(project, _signed(human, "test-canon"))
    _hold(project, _payload("test-tuner"))

    terms = _terms(phase, config)

    assert "check-at-head:test-canon" not in terms
    assert "check-at-head:test-tuner" in terms


def _terminal(root: Path, argv: list[str], *replies: tuple[str, str]) -> tuple[int, str]:
    leader, follower = pty.openpty()
    try:
        try:
            process = subprocess.Popen(
                [sys.executable, "-c", ORCHESTRA, *argv],
                cwd=root,
                stdin=follower,
                stdout=follower,
                stderr=follower,
                start_new_session=True,
            )
        finally:
            os.close(follower)
        screen = bytearray()
        waiting = list(replies)
        answered = 0
        deadline = time.monotonic() + TERMINAL_SECONDS
        while True:
            if time.monotonic() > deadline:
                process.kill()
                pytest.fail(f"the command did not finish: {screen.decode(errors='replace')}")
            if not select.select([leader], [], [], 0.1)[0]:
                continue
            chunk = b""
            with contextlib.suppress(OSError):
                chunk = os.read(leader, 4096)
            if not chunk:
                break
            screen += chunk
            if waiting and waiting[0][0].encode() in screen[answered:]:
                answered = len(screen)
                os.write(leader, waiting.pop(0)[1].encode())
        return process.wait(TERMINAL_SECONDS), screen.decode("utf-8", errors="replace")
    finally:
        os.close(leader)


CONFIRM = ("to quarantine it:", f"{LINT}\n")
PROMPT = f"Type {LINT} to quarantine it"


def _command(root: Path, key: Path | None, approver: str = HUMAN) -> list[str]:
    argv = ["levels", "quarantine", "--cwd", str(root), "--store", str(root)]
    argv += ["--check", LINT, "--reason", REASON, "--expires", FUTURE, "--approver", approver]
    return argv if key is None else [*argv, "--key", str(key)]


def _held_records(root: Path) -> list[Record]:
    return open_store(root).list(QUARANTINE_TYPE)


def _verifies(payload: JsonObject, key: Key, tmp_path: Path) -> bool:
    allowed = tmp_path / "check-signers"
    allowed.write_text(_line(key) + "\n", encoding="utf-8")
    signature = tmp_path / "check.sig"
    signature.write_text(str(payload["signature"]), encoding="utf-8")
    done = subprocess.run(
        [
            "ssh-keygen",
            "-Y",
            "verify",
            "-f",
            str(allowed),
            "-I",
            HUMAN,
            "-n",
            NAMESPACE,
            "-s",
            str(signature),
        ],
        input=_canonical(payload),
        capture_output=True,
        check=False,
    )
    return done.returncode == 0


def test_command_signs_the_record_which_then_takes_effect(
    repo: Path, tmp_path: Path, human: Key, capsys: pytest.CaptureFixture[str]
) -> None:
    _trust(repo, _line(human))

    code, screen = _terminal(repo, _command(repo, human.private), CONFIRM)

    assert code == 0, screen
    (held,) = _held_records(repo)
    assert {name: held["payload"][name] for name in SIGNED_FIELDS} == _payload(LINT)
    assert _verifies(held["payload"], human, tmp_path)
    assert _levels_run(repo, capsys)[1] == {LINT: "advise", TYPES: "block", SOFT: "advise"}


def test_command_reads_a_passphrase_from_the_terminal(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    locked = _key(tmp_path / "keys", "locked", PASSPHRASE)
    _trust(repo, _line(locked))
    asked = tmp_path / "askpass-ran"
    askpass = tmp_path / "askpass"
    askpass.write_text(f'#!/bin/sh\ntouch "{asked}"\nexit 1\n', encoding="utf-8")
    askpass.chmod(0o755)
    monkeypatch.delenv("SSH_ASKPASS_REQUIRE")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("SSH_ASKPASS", str(askpass))

    code, screen = _terminal(
        repo, _command(repo, locked.private), CONFIRM, ("Enter passphrase", f"{PASSPHRASE}\n")
    )

    assert code == 0, screen
    assert screen.index(PROMPT) < screen.index("Enter passphrase")
    assert not asked.exists()
    (held,) = _held_records(repo)
    assert _verifies(held["payload"], locked, tmp_path)


def test_command_refuses_a_wrong_passphrase_and_writes_nothing(repo: Path, tmp_path: Path) -> None:
    locked = _key(tmp_path / "keys", "locked", PASSPHRASE)
    _trust(repo, _line(locked))

    code, screen = _terminal(
        repo, _command(repo, locked.private), CONFIRM, ("Enter passphrase", "wrong\n")
    )

    assert code != 0, screen
    assert "cannot sign the quarantine" in screen
    assert _held_records(repo) == []


@pytest.mark.parametrize("failing", ["missing-file", "not-a-key", "public-key-without-agent"])
def test_command_refuses_a_failing_key_and_writes_nothing(
    repo: Path, tmp_path: Path, human: Key, failing: str
) -> None:
    _trust(repo, _line(human))
    lone = tmp_path / "lone"
    lone.mkdir()
    key = lone / "key.pub"
    if failing == "not-a-key":
        key.write_text("not a key\n", encoding="utf-8")
        key.chmod(0o600)
    elif failing == "public-key-without-agent":
        key.write_text(human.public + "\n", encoding="utf-8")

    code, screen = _terminal(repo, _command(repo, key), CONFIRM)

    assert code != 0, screen
    assert "cannot sign the quarantine" in screen
    assert _held_records(repo) == []


@pytest.mark.parametrize("configured", ["nothing", "signing-key-variable", "attest-key"])
def test_command_refuses_without_the_key_flag_and_writes_nothing(
    repo: Path,
    tmp_path: Path,
    human: Key,
    monkeypatch: pytest.MonkeyPatch,
    configured: str,
) -> None:
    _trust(repo, _line(human))
    if configured == "signing-key-variable":
        monkeypatch.setenv("ORCHESTRA_SIGNING_KEY", str(human.private))
    elif configured == "attest-key":
        default = tmp_path / "home" / ".config" / "tuner" / "attest_key"
        default.parent.mkdir(parents=True)
        shutil.copy(human.private, default)

    code, screen = _terminal(repo, _command(repo, None), CONFIRM)

    assert code != 0, screen
    assert "--key" in screen
    assert PROMPT not in screen
    assert _held_records(repo) == []


@pytest.mark.parametrize(
    "state",
    [
        "no-file",
        "no-default-branch",
        "other-principal",
        "no-namespaces-option",
        "other-namespaces",
        "working-tree-only",
    ],
)
def test_command_refuses_before_the_prompt_without_a_trusted_line(
    tmp_path: Path, human: Key, state: str
) -> None:
    root = _fresh_repo(tmp_path / "repo", "trunk" if state == "no-default-branch" else "main")
    if state == "no-default-branch":
        _commit_signers(root, _line(human))
    elif state == "other-principal":
        _trust(root, _line(human, OTHER))
    elif state == "no-namespaces-option":
        _trust(root, _line(human, options=""))
    elif state == "other-namespaces":
        _trust(root, _line(human, options=f'namespaces="{OTHER_NAMESPACES}"'))
    elif state == "working-tree-only":
        path = root / SIGNERS
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_line(human) + "\n", encoding="utf-8")

    code, screen = _terminal(root, _command(root, human.private), CONFIRM)

    assert code != 0, screen
    assert SIGNERS in screen
    assert HUMAN in screen
    assert PROMPT not in screen
    assert _held_records(root) == []


@pytest.mark.parametrize(
    ("principals", "options"),
    [
        (None, ""),
        (OTHER, f'namespaces="{NAMESPACE}"'),
        (HUMAN, f'namespaces="{OTHER_NAMESPACES}"'),
        (HUMAN, f'namespaces="{NAMESPACE}",valid-before="20000101"'),
    ],
    ids=["unlisted-key", "key-of-another-principal", "key-without-namespace", "expired-line"],
)
def test_command_refuses_a_signature_that_would_not_take_effect_and_supersedes_nothing(
    repo: Path, human: Key, attacker: Key, principals: str | None, options: str
) -> None:
    extra = [] if principals is None else [_line(attacker, principals, options)]
    _trust(repo, _line(human), *extra)
    standing = _hold(open_store(repo), _signed(human, LINT, "2998-01-01"))

    code, screen = _terminal(repo, _command(repo, attacker.private), CONFIRM)

    assert code != 0, screen
    assert "does not verify" in screen
    (held,) = _held_records(repo)
    assert (held["id"], held["revision"], held["lifecycle_state"]) == (
        standing["id"],
        standing["revision"],
        "active",
    )
    assert _applied(repo) == {LINT}

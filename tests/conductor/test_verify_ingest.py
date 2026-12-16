from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest
from canon_support import create, make_project
from quarantine_support import temporary_key

from orchestra import cli
from orchestra.canon.project import open_store
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.tools import Git
from orchestra.tuner.evidence.check_signing import sign_result, verify_result
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE

SIGNERS = ".tuner/allowed_signers"
REFUSED = "bundle refused"

CONFIG = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[checks.good]
kind = "static"
command = "true"

[checks.bad]
kind = "static"
command = "false"

[levels.nightly]
trigger = "schedule"
area = "levels"
budget = 60
checks = ["good", "bad"]
"""


@pytest.fixture(autouse=True)
def _unpinned_store(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CANON_STORE", "ORCHESTRA_STORE"):
        monkeypatch.delenv(name, raising=False)


def _git(root: Path, *args: str) -> str:
    return Git(root).text(*args)


def _commit(root: Path) -> str:
    _git(root, "add", "-A", "-f")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c", "--allow-empty")
    return _git(root, "rev-parse", "HEAD")


def _signer_line(key: Path, namespace: str = "tuner-check") -> str:
    kind, blob = key.with_suffix(".pub").read_text(encoding="utf-8").split()[:2]
    return f'ci namespaces="{namespace}" {kind} {blob}\n'


def _write_signers(root: Path, text: str) -> None:
    path = root / SIGNERS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@dataclass
class World:
    repo: Path
    store: Path
    bundle: Path
    key: Path
    stranger: Path
    capsys: pytest.CaptureFixture[str]
    monkeypatch: pytest.MonkeyPatch

    def produce(self, key: Path | None = None) -> list[JsonObject]:
        argv = ["levels", "run", "--cwd", str(self.repo), "--level", "nightly"]
        cli.main([*argv, "--bundle", str(self.bundle), "--key", str(key or self.key)])
        self.capsys.readouterr()
        results: list[JsonObject] = json.loads(self.bundle.read_text(encoding="utf-8"))
        assert [result["check"] for result in results] == ["good", "bad"]
        return results

    def write(self, results: Sequence[JsonValue]) -> None:
        self.bundle.write_text(json.dumps(list(results)), encoding="utf-8")

    def resigned(self, payload: JsonObject) -> JsonObject:
        return {**payload, "signature": sign_result(payload, self.key)}

    def ingest(self) -> tuple[int, str]:
        argv = ["verify", "ingest", "--bundle", str(self.bundle)]
        code = cli.main([*argv, "--cwd", str(self.repo), "--store", str(self.store)])
        return code, self.capsys.readouterr().err

    def payloads(self) -> list[JsonObject]:
        records = open_store(self.store).list(CHECK_RUN_TYPE)
        return sorted((record["payload"] for record in records), key=_identity)

    def assert_refused(self) -> None:
        code, err = self.ingest()
        assert code == 1, err
        assert REFUSED in err
        assert self.payloads() == []


def _identity(payload: JsonObject) -> str:
    return json.dumps(payload, sort_keys=True)


def _sorted(payloads: Sequence[JsonObject]) -> list[JsonObject]:
    return sorted(payloads, key=_identity)


@pytest.fixture
def world(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> World:
    key = temporary_key(tmp_path / "keys")
    stranger = temporary_key(tmp_path / "stranger")
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "orchestra.toml").write_text(CONFIG, encoding="utf-8")
    _write_signers(repo, _signer_line(key))
    _commit(repo)
    store = tmp_path / "store"
    create(make_project(store), "composer:area", "levels", {"title": "Levels"})
    return World(repo, store, tmp_path / "bundle.json", key, stranger, capsys, monkeypatch)


def test_a_signed_bundle_writes_each_payload_unchanged(world: World) -> None:
    results = world.produce()
    code, err = world.ingest()
    assert code == 0, err
    stored = world.payloads()
    assert stored == _sorted(results)
    signers = _signer_line(world.key).encode()
    assert all(verify_result(payload, signers) for payload in stored)


def test_a_signed_result_is_recorded_under_its_level(world: World) -> None:
    world.produce()
    code, err = world.ingest()
    assert code == 0, err
    records = open_store(world.store).list(CHECK_RUN_TYPE)
    assert [record["subject"] for record in records] == ["nightly", "nightly"]


def test_a_signed_bundle_ingested_twice_writes_no_duplicate(world: World) -> None:
    results = world.produce()
    assert world.ingest()[0] == 0
    code, err = world.ingest()
    assert code == 0, err
    assert world.payloads() == _sorted(results)


def test_only_the_new_signed_result_is_added_to_ingested_ones(world: World) -> None:
    good, bad = world.produce()
    world.write([good])
    assert world.ingest()[0] == 0
    world.write([good, bad])
    code, err = world.ingest()
    assert code == 0, err
    assert world.payloads() == _sorted([good, bad])


def test_a_signed_result_repeated_in_one_bundle_is_written_once(world: World) -> None:
    good, _ = world.produce()
    world.write([good, good])
    code, err = world.ingest()
    assert code == 0, err
    assert world.payloads() == [good]


def test_signed_results_are_trusted_from_the_default_branch_not_the_checkout(
    world: World,
) -> None:
    results = world.produce()
    _git(world.repo, "checkout", "-q", "-b", "feature")
    _write_signers(world.repo, _signer_line(world.stranger))
    _commit(world.repo)
    code, err = world.ingest()
    assert code == 0, err
    assert world.payloads() == _sorted(results)


def test_signed_results_are_trusted_from_the_remote_default_branch(world: World) -> None:
    results = world.produce()
    _git(world.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _write_signers(world.repo, _signer_line(world.stranger))
    _commit(world.repo)
    code, err = world.ingest()
    assert code == 0, err
    assert world.payloads() == _sorted(results)


def test_a_signed_result_with_a_reformatted_signature_is_not_written_twice(world: World) -> None:
    good, _ = world.produce()
    world.write([good])
    assert world.ingest()[0] == 0
    world.write([{**good, "signature": f"{good['signature']}\n"}])
    code, err = world.ingest()
    assert code == 0, err
    assert world.payloads() == [good]


def test_ingested_signed_results_leave_a_valid_readable_store(world: World) -> None:
    world.produce()
    code, err = world.ingest()
    assert code == 0, err
    assert len(world.payloads()) == 2
    assert open_store(world.store).validate() == []
    world.monkeypatch.chdir(world.store)
    for argv in (["handoff"], ["status"]):
        assert cli.main(argv) == 0, world.capsys.readouterr().err


@pytest.mark.parametrize("signature", [None, "", "not a signature", 7])
def test_refuses_a_result_without_a_usable_signature(world: World, signature: JsonValue) -> None:
    good, bad = world.produce()
    stripped = {name: value for name, value in bad.items() if name != "signature"}
    if signature is not None:
        stripped["signature"] = signature
    world.write([good, stripped])
    world.assert_refused()


@pytest.mark.parametrize(
    ("field", "value"),
    [("result", "pass"), ("revision", "0" * 40), ("extra", "added")],
)
def test_refuses_a_tampered_result(world: World, field: str, value: str) -> None:
    good, bad = world.produce()
    world.write([good, {**bad, field: value}])
    world.assert_refused()


def test_refuses_a_bundle_from_an_unknown_key(world: World) -> None:
    world.produce(world.stranger)
    world.assert_refused()


def test_refuses_the_whole_bundle_for_one_result_from_an_unknown_key(world: World) -> None:
    _, bad = world.produce(world.stranger)
    good, _ = world.produce()
    world.write([good, bad])
    world.assert_refused()


def test_refuses_a_key_added_only_in_the_worktree(world: World) -> None:
    world.produce(world.stranger)
    _write_signers(world.repo, _signer_line(world.key) + _signer_line(world.stranger))
    world.assert_refused()


def test_refuses_a_key_added_only_on_the_checked_out_branch(world: World) -> None:
    _git(world.repo, "checkout", "-q", "-b", "feature")
    _write_signers(world.repo, _signer_line(world.stranger))
    _commit(world.repo)
    world.produce(world.stranger)
    world.assert_refused()


def test_refuses_when_the_default_branch_has_no_allowed_signers(world: World) -> None:
    world.produce()
    _git(world.repo, "rm", "-q", SIGNERS)
    _commit(world.repo)
    _write_signers(world.repo, _signer_line(world.key))
    world.assert_refused()


def test_refuses_a_key_that_is_not_allowed_to_vouch_for_checks(world: World) -> None:
    world.produce()
    _write_signers(world.repo, _signer_line(world.key, "tuner-quarantine"))
    _commit(world.repo)
    world.assert_refused()


@pytest.mark.parametrize(
    "content",
    [b"", b"not json", b"\xff\xfe", b"{}", b"null", b"[]"],
    ids=["no-bytes", "not-json", "not-utf8", "object", "null", "no-results"],
)
def test_refuses_a_malformed_or_empty_bundle(world: World, content: bytes) -> None:
    world.bundle.write_bytes(content)
    world.assert_refused()


def test_refuses_a_bundle_file_that_does_not_exist(world: World) -> None:
    world.assert_refused()


@pytest.mark.parametrize(
    "entry", [{}, None, [], "text"], ids=["empty-object", "null", "list", "text"]
)
def test_refuses_the_whole_bundle_for_one_malformed_entry(world: World, entry: JsonValue) -> None:
    good, _ = world.produce()
    world.write([good, entry])
    world.assert_refused()


@pytest.mark.parametrize(
    "changes",
    [
        {"result": "maybe"},
        {"revision": 7},
        {"criterion_id": "unrelated"},
        {"check": ""},
        {"unknown_field": "x"},
    ],
    ids=["bad-result", "bad-revision", "foreign-criterion", "no-check", "unknown-field"],
)
def test_refuses_the_whole_bundle_for_a_vouched_but_malformed_result(
    world: World, changes: JsonObject
) -> None:
    good, bad = world.produce()
    body = {name: value for name, value in bad.items() if name != "signature"}
    world.write([good, world.resigned({**body, **changes})])
    world.assert_refused()

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.config.project_config import CheckSpec
from orchestra.tuner.evidence import check_signing
from orchestra.tuner.evidence.records import CheckRun, read_check_run
from orchestra.tuner.evidence.reuse import find_reusable, is_reusable

EXEC = "exec-digest-1"
SCOPE = "scope-digest-1"
CHECK = CheckSpec(id="lint", kind="command", command="ruff check .", deterministic=True)


def _generate_key(directory: Path, name: str) -> tuple[Path, str]:
    key_path = directory / name
    subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(key_path), "-q"],
        check=True,
        capture_output=True,
    )
    public = subprocess.check_output(["ssh-keygen", "-y", "-f", str(key_path)], text=True).strip()
    return key_path, " ".join(public.split()[:2])


def _allowlist(blob: str) -> bytes:
    return f'signer namespaces="tuner-check" {blob}\n'.encode()


def _run(payload: JsonObject) -> CheckRun:
    record: Record = {
        "id": "rec-run",
        "record_type": "tuner:check-run",
        "subject": "lint",
        "payload": payload,
        "lifecycle_state": "recorded",
        "relationships": {},
        "revision": "sha256:0",
        "recorded_at": "2026-11-01T00:00:00Z",
    }
    return read_check_run(record)


def _body(**fields: JsonValue) -> JsonObject:
    return {
        "criterion_id": "lint",
        "revision": "abc",
        "effort": "e",
        "method": "check",
        "signed_by": "",
        **fields,
    }


def _signed(key: Path, body: JsonObject) -> CheckRun:
    return _run({**body, "signature": check_signing.sign_result(body, key)})


def _candidate(key: Path, **overrides: JsonValue) -> CheckRun:
    fields: JsonObject = {
        "check": "lint",
        "result": "pass",
        "execution_digest": EXEC,
        "scope_digest": SCOPE,
        **overrides,
    }
    return _signed(key, _body(**fields))


def test_matching_candidate_outside_scope_change_is_reused(tmp_path: Path) -> None:
    key, blob = _generate_key(tmp_path, "k")
    candidate = _candidate(key, tree_digest="old-tree")
    assert is_reusable(candidate, CHECK, EXEC, SCOPE, _allowlist(blob)) is True


def test_unrelated_digest_change_outside_scope_is_reused(tmp_path: Path) -> None:
    key, blob = _generate_key(tmp_path, "k")
    candidate = _candidate(key, unrelated_digest="a")
    assert is_reusable(candidate, CHECK, EXEC, SCOPE, _allowlist(blob)) is True


def test_matching_sarif_candidate_is_never_reused(tmp_path: Path) -> None:
    key, blob = _generate_key(tmp_path, "k")
    candidate = _candidate(key)
    check = replace(CHECK, command="ruff check -o {sarif} .", sarif=True)
    assert is_reusable(candidate, check, EXEC, SCOPE, _allowlist(blob)) is False


def test_differing_scope_digest_tree_change_is_not_reused(tmp_path: Path) -> None:
    key, blob = _generate_key(tmp_path, "k")
    candidate = _candidate(key)
    assert is_reusable(candidate, CHECK, EXEC, "scope-digest-2", _allowlist(blob)) is False


def test_missing_scope_digest_tree_is_not_reused(tmp_path: Path) -> None:
    key, blob = _generate_key(tmp_path, "k")
    candidate = _signed(key, _body(check="lint", result="pass", execution_digest=EXEC))
    assert is_reusable(candidate, CHECK, EXEC, SCOPE, _allowlist(blob)) is False


def test_non_deterministic_check_is_not_reused(tmp_path: Path) -> None:
    key, blob = _generate_key(tmp_path, "k")
    check = replace(CHECK, deterministic=False)
    assert is_reusable(_candidate(key), check, EXEC, SCOPE, _allowlist(blob)) is False


def test_execution_identity_differs_is_not_reused(tmp_path: Path) -> None:
    key, blob = _generate_key(tmp_path, "k")
    assert is_reusable(_candidate(key), CHECK, "exec-digest-2", SCOPE, _allowlist(blob)) is False


def test_missing_execution_identity_is_not_reused(tmp_path: Path) -> None:
    key, blob = _generate_key(tmp_path, "k")
    candidate = _signed(key, _body(check="lint", result="pass", scope_digest=SCOPE))
    assert is_reusable(candidate, CHECK, EXEC, SCOPE, _allowlist(blob)) is False


def test_unsigned_candidate_is_not_reused(tmp_path: Path) -> None:
    _, blob = _generate_key(tmp_path, "k")
    candidate = _run(_body(check="lint", result="pass", execution_digest=EXEC, scope_digest=SCOPE))
    assert is_reusable(candidate, CHECK, EXEC, SCOPE, _allowlist(blob)) is False


def test_signer_not_allowed_is_not_reused(tmp_path: Path) -> None:
    key, _ = _generate_key(tmp_path, "k")
    _, other_blob = _generate_key(tmp_path, "other")
    assert is_reusable(_candidate(key), CHECK, EXEC, SCOPE, _allowlist(other_blob)) is False


def test_failed_result_is_not_reused(tmp_path: Path) -> None:
    key, blob = _generate_key(tmp_path, "k")
    candidate = _candidate(key, result="fail")
    assert is_reusable(candidate, CHECK, EXEC, SCOPE, _allowlist(blob)) is False


def test_find_reusable_newest_wins_outside_scope(tmp_path: Path) -> None:
    key, blob = _generate_key(tmp_path, "k")
    older = _candidate(key, run="1")
    newer = _candidate(key, run="2")
    found = find_reusable([older, newer], CHECK, EXEC, SCOPE, _allowlist(blob))
    assert found == newer


def test_find_reusable_skips_failed_newest_and_none_when_empty(tmp_path: Path) -> None:
    key, blob = _generate_key(tmp_path, "k")
    older = _candidate(key, run="1")
    failed = _candidate(key, run="2", result="fail")
    signers = _allowlist(blob)
    assert find_reusable([older, failed], CHECK, EXEC, SCOPE, signers) == older
    assert find_reusable([failed], CHECK, EXEC, SCOPE, signers) is None


def test_flaky_candidate_is_never_reused(tmp_path: Path) -> None:
    key, blob = _generate_key(tmp_path, "k")
    assert is_reusable(_candidate(key, flaky=True), CHECK, EXEC, SCOPE, _allowlist(blob)) is False
    assert is_reusable(_candidate(key, flaky=False), CHECK, EXEC, SCOPE, _allowlist(blob)) is True

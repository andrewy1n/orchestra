from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from orchestra.tuner.evidence import check_signing

PAYLOAD = {"check": "lint", "status": "pass", "sha": "abc123"}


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


def _signed(key: Path) -> dict[str, object]:
    return {**PAYLOAD, "signature": check_signing.sign_result(PAYLOAD, key)}


def test_verify_valid_signature_verifies(tmp_path: Path) -> None:
    key, blob = _generate_key(tmp_path, "k")
    assert check_signing.verify_result(_signed(key), _allowlist(blob)) is True


def test_verify_tampered_payload_fails(tmp_path: Path) -> None:
    key, blob = _generate_key(tmp_path, "k")
    record = _signed(key)
    record["status"] = "fail"
    assert check_signing.verify_result(record, _allowlist(blob)) is False


def test_verify_key_not_in_allow_list_fails(tmp_path: Path) -> None:
    key, _ = _generate_key(tmp_path, "k")
    _, other_blob = _generate_key(tmp_path, "other")
    assert check_signing.verify_result(_signed(key), _allowlist(other_blob)) is False


def test_verify_unsigned_fails(tmp_path: Path) -> None:
    _, blob = _generate_key(tmp_path, "k")
    assert check_signing.verify_result(dict(PAYLOAD), _allowlist(blob)) is False
    assert check_signing.verify_result({**PAYLOAD, "signature": ""}, _allowlist(blob)) is False


def test_verify_malformed_signature_fails(tmp_path: Path) -> None:
    _, blob = _generate_key(tmp_path, "k")
    record = {**PAYLOAD, "signature": "not a signature"}
    assert check_signing.verify_result(record, _allowlist(blob)) is False


def test_verify_signature_field_excluded_from_signed_bytes(tmp_path: Path) -> None:
    key, blob = _generate_key(tmp_path, "k")
    signature = check_signing.sign_result({**PAYLOAD, "signature": "ignored"}, key)
    assert "BEGIN SSH SIGNATURE" in signature
    record = {**PAYLOAD, "signature": signature}
    assert check_signing.verify_result(record, _allowlist(blob)) is True


def test_verify_signature_is_nonempty_text(tmp_path: Path) -> None:
    key, _ = _generate_key(tmp_path, "k")
    assert "BEGIN SSH SIGNATURE" in check_signing.sign_result(PAYLOAD, key)


def test_signing_key_env_var_wins(tmp_path: Path) -> None:
    env_key = tmp_path / "env_key"
    env_key.write_text("x")
    default = tmp_path / ".config" / "tuner" / "attest_key"
    default.parent.mkdir(parents=True)
    default.write_text("x")
    result = check_signing.signing_key({"ORCHESTRA_SIGNING_KEY": str(env_key)}, tmp_path)
    assert result == env_key


def test_signing_key_default_path_used_when_it_exists(tmp_path: Path) -> None:
    default = tmp_path / ".config" / "tuner" / "attest_key"
    default.parent.mkdir(parents=True)
    default.write_text("x")
    assert check_signing.signing_key({}, tmp_path) == default


def test_no_key_returns_none_when_nothing_exists(tmp_path: Path) -> None:
    assert check_signing.signing_key({}, tmp_path) is None


def test_signing_key_failure_raises(tmp_path: Path) -> None:
    bad = tmp_path / "missing_key"
    with pytest.raises(subprocess.CalledProcessError):
        check_signing.sign_result(PAYLOAD, bad)

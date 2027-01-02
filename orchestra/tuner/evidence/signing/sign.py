"""Sign and verify payload bytes in an allowlist namespace."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

SigningError = subprocess.CalledProcessError


@dataclass(frozen=True)
class SignFailure:
    detail: str


def canonical_bytes(body: Mapping[str, object]) -> bytes:
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def try_sign(
    namespace: str, payload: bytes, key_path: Path | str, *, terminal_passphrase: bool = False
) -> str | SignFailure:
    env = {**os.environ, "SSH_ASKPASS_REQUIRE": "never"} if terminal_passphrase else None
    completed = subprocess.run(
        ["ssh-keygen", "-Y", "sign", "-f", str(key_path), "-n", namespace],
        input=payload,
        check=False,
        capture_output=True,
        env=env,
    )
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        return SignFailure(detail or f"ssh-keygen exited with code {completed.returncode}")
    return completed.stdout.decode("utf-8")


def sign(namespace: str, payload: bytes, key_path: Path | str) -> str:
    """Return the signature text for payload bytes in namespace."""
    completed = subprocess.run(
        [
            "ssh-keygen",
            "-Y",
            "sign",
            "-f",
            str(key_path),
            "-n",
            namespace,
        ],
        input=payload,
        check=True,
        capture_output=True,
    )
    return completed.stdout.decode("utf-8")


def verify(
    namespace: str,
    payload: bytes,
    signature: str | bytes,
    allowlist_bytes: bytes,
) -> bool:
    """True when any allowlist principal verifies payload in namespace."""
    return _verifies(namespace, payload, signature, allowlist_bytes, _principals(allowlist_bytes))


def verify_principal(
    namespace: str, payload: bytes, signature: str, allowlist_bytes: bytes, principal: str
) -> bool:
    return _verifies(namespace, payload, signature, allowlist_bytes, (principal,))


def _verifies(
    namespace: str,
    payload: bytes,
    signature: str | bytes,
    allowlist_bytes: bytes,
    principals: Sequence[str],
) -> bool:
    if not principals or not allowlist_bytes:
        return False
    sig_bytes = signature.encode("utf-8") if isinstance(signature, str) else bytes(signature)
    if not sig_bytes:
        return False
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        allowlist_path = directory / "allowed_signers"
        sig_path = directory / "payload.sig"
        allowlist_path.write_bytes(allowlist_bytes)
        sig_path.write_bytes(sig_bytes)
        for principal in principals:
            completed = subprocess.run(
                [
                    "ssh-keygen",
                    "-Y",
                    "verify",
                    "-f",
                    str(allowlist_path),
                    "-I",
                    principal,
                    "-n",
                    namespace,
                    "-s",
                    str(sig_path),
                ],
                input=payload,
                capture_output=True,
                check=False,
            )
            if completed.returncode == 0:
                return True
    return False


def _principals(allowlist_bytes: bytes) -> list[str]:
    try:
        text = allowlist_bytes.decode("utf-8")
    # nosemgrep: orchestra.fail-loud-except -- an undecodable allowlist verifies nothing, which fails closed
    except UnicodeDecodeError:
        return []
    principals: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        principals.append(stripped.split()[0])
    return principals

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path

from orchestra.tuner.evidence.record_facts import check_run_signature
from orchestra.tuner.evidence.signing import sign as _sign
from orchestra.tuner.evidence.signing.sign import SignFailure, SigningError

NAMESPACE = "tuner-check"
KEY_ENV = "ORCHESTRA_SIGNING_KEY"

__all__ = [
    "SignFailure",
    "SigningError",
    "sign_result",
    "signing_key",
    "try_sign_result",
    "verify_result",
]


def signing_key(env: Mapping[str, str] | None = None, home: Path | None = None) -> Path | None:
    environ = os.environ if env is None else env
    configured = environ.get(KEY_ENV)
    if configured:
        return Path(configured)
    default = (home if home is not None else Path.home()) / ".config" / "tuner" / "attest_key"
    return default if default.is_file() else None


def _canonical(payload: Mapping[str, object]) -> bytes:
    body = {name: value for name, value in payload.items() if name != "signature"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sign_result(payload: Mapping[str, object], key: Path | str) -> str:
    return _sign.sign(NAMESPACE, _canonical(payload), key)


def try_sign_result(payload: Mapping[str, object], key: Path | str) -> str | SignFailure:
    return _sign.try_sign(NAMESPACE, _canonical(payload), key)


def verify_result(payload: Mapping[str, object], allowed_signers_bytes: bytes) -> bool:
    signature = check_run_signature(payload)
    if not isinstance(signature, str) or not signature.strip():
        return False
    return _sign.verify(NAMESPACE, _canonical(payload), signature, allowed_signers_bytes)

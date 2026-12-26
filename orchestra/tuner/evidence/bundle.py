from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path

from orchestra.canon.types import JsonObject
from orchestra.tools.errors import OrchestraError
from orchestra.tuner.evidence.check_signing import SignFailure, try_sign_result
from orchestra.tuner.evidence.record_facts import with_signature


class BundleError(OrchestraError, ValueError):
    pass


def sign_bundle(payloads: Sequence[JsonObject], key: Path) -> list[JsonObject]:
    if not payloads:
        raise BundleError("the run has no result to sign")
    signed: list[JsonObject] = []
    for payload in payloads:
        signature = try_sign_result(payload, key)
        if isinstance(signature, SignFailure):
            raise BundleError(f"cannot sign the bundle with {key}: {signature.detail}")
        signed.append(with_signature(payload, signature))
    return signed


def write_bundle(path: Path, results: Sequence[JsonObject]) -> None:
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=".bundle-")
    staged = Path(name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(list(results), stream, indent=2)
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)

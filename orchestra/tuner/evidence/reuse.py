from __future__ import annotations

from collections.abc import Sequence

from orchestra.canon.check_run import CheckRun
from orchestra.config.project_config import CheckSpec
from orchestra.tuner.evidence.check_signing import verify_result


def is_reusable(
    candidate: CheckRun,
    check: CheckSpec,
    execution_digest: str,
    scope_digest: str,
    allowed_signers: bytes,
) -> bool:
    if not check.deterministic or check.sarif:
        return False
    if candidate.result != "pass" or candidate.flaky is True:
        return False
    if candidate.execution_digest != execution_digest or candidate.scope_digest != scope_digest:
        return False
    return verify_result(candidate.signed_payload(), allowed_signers)


def find_reusable(
    candidates: Sequence[CheckRun],
    check: CheckSpec,
    execution_digest: str,
    scope_digest: str,
    allowed_signers: bytes,
) -> CheckRun | None:
    for candidate in reversed(candidates):
        if is_reusable(candidate, check, execution_digest, scope_digest, allowed_signers):
            return candidate
    return None

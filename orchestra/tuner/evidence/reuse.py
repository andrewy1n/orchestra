from __future__ import annotations

from collections.abc import Mapping, Sequence

from orchestra.canon.project_config import CheckSpec
from orchestra.tuner.evidence.check_signing import verify_result


def is_reusable(
    candidate: Mapping[str, object],
    check: CheckSpec,
    execution_digest: str,
    scope_digest: str,
    allowed_signers: bytes,
) -> bool:
    if not check.deterministic or check.sarif:
        return False
    if candidate.get("result") != "pass" or candidate.get("flaky") is True:
        return False
    candidate_execution = candidate.get("execution_digest")
    if not isinstance(candidate_execution, str) or candidate_execution != execution_digest:
        return False
    candidate_scope = candidate.get("scope_digest")
    if not isinstance(candidate_scope, str) or candidate_scope != scope_digest:
        return False
    return verify_result(candidate, allowed_signers)


def find_reusable(
    candidates: Sequence[Mapping[str, object]],
    check: CheckSpec,
    execution_digest: str,
    scope_digest: str,
    allowed_signers: bytes,
) -> Mapping[str, object] | None:
    for candidate in reversed(candidates):
        if is_reusable(candidate, check, execution_digest, scope_digest, allowed_signers):
            return candidate
    return None

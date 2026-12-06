from __future__ import annotations

from orchestra.canon.project import Project
from orchestra.canon.types import Record

ROUTINE_CHECKS = ("documentation", "packaging", "final-verification")
COMMAND_AMENDMENT_KEY = "amended_verify_command_for"


def amend_acceptance(
    project: Project,
    acceptance_id: str,
    *,
    expected_revision: str,
    basis: str,
    equivalent_command: str | None = None,
    routine_check: str | None = None,
) -> Record:
    del project
    raise ValueError(
        f"acceptance {acceptance_id!r} cannot be amended at revision {expected_revision!r}; "
        "score:acceptance and conductor:assignment-amendment are retired"
        f" (basis {basis!r}, equivalent_command {equivalent_command!r},"
        f" routine_check {routine_check!r})"
    )

"""The phase-level suite is documented as the full run."""

from __future__ import annotations

import re

from conftest import REPO_ROOT


def _verification_guide() -> str:
    return re.sub(r"\s+", " ", (REPO_ROOT / "docs/verification.md").read_text())


def test_phase_suite_is_documented_while_task_close_checks_stay_static() -> None:
    reviewer = (REPO_ROOT / "agents" / "reviewer.md").read_text()
    assert "tier-2" not in reviewer and "tier2" not in reviewer

    guide = _verification_guide()
    assert "`[checks.<id>]`" in guide
    assert "`phase-verify`" in guide
    assert (
        "At `task-close`, the `task` level runs static checks, `test-impacted`, "
        "and meta-verifiers on the task diff." in guide
    )
    for kind in ("static", "dynamic", "review", "human"):
        assert kind in guide
    for gate in ("block", "advise"):
        assert gate in guide
    assert "tier-2" not in guide and "tier2" not in guide

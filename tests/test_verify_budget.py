"""The phase-level suite is documented as the full run."""

from __future__ import annotations

import re

from conftest import REPO_ROOT


def _testing_section(name: str) -> str:
    text = (REPO_ROOT / name).read_text()
    start = text.index("## Testing")
    rest = text[start + len("## Testing") :]
    end = rest.find("\n## ")
    section = rest if end < 0 else rest[:end]
    return re.sub(r"\s+", " ", section)


def test_phase_suite_is_documented_while_task_close_checks_stay_static():
    reviewer = (REPO_ROOT / "agents" / "reviewer.md").read_text()
    assert "tier-2" not in reviewer and "tier2" not in reviewer

    readme = _testing_section("README.md")
    assert "`[checks.<id>]`" in readme
    assert "`phase-verify`" in readme
    assert "The `task` level binds only static checks to the `task-close` trigger" in readme
    for kind in ("static", "dynamic", "review", "human"):
        assert kind in readme
    for gate in ("block", "advise"):
        assert gate in readme
    assert "tier-2" not in readme and "tier2" not in readme

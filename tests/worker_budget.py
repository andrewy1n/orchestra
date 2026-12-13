"""Direct `pytest -n auto` runs join the same queue as delivery."""

from __future__ import annotations

import os
from collections.abc import Generator
from contextlib import ExitStack

import pytest


@pytest.hookimpl(wrapper=True, optionalhook=True)
def pytest_xdist_auto_num_workers(config: pytest.Config) -> Generator[None, int, int]:
    from orchestra.conductor.verification.levels import budget

    requested = yield
    if config.getoption("collectonly"):
        return requested
    lease = ExitStack()
    config.add_cleanup(lease.close)
    lease.enter_context(budget.verification_slot("pytest"))
    settings = budget.child_environment(os.environ)
    lease.enter_context(budget.exported(settings))
    return min(requested, int(settings[budget.WORKERS]))

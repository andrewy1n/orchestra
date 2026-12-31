"""Direct `pytest -n auto` runs join the same queue as delivery."""

from __future__ import annotations

import os
from collections.abc import Generator
from contextlib import ExitStack
from pathlib import Path

import pytest

_SMALL_FILES = 10
_SMALL_WORKERS = 2


def _small_run(config: pytest.Config) -> bool:
    if config.args_source is not pytest.Config.ArgsSource.ARGS:
        return False
    if not 0 < len(config.args) <= _SMALL_FILES:
        return False
    start: Path = config.invocation_params.dir
    return all((start / argument.split("::", 1)[0]).is_file() for argument in config.args)


@pytest.hookimpl(wrapper=True, optionalhook=True)
def pytest_xdist_auto_num_workers(config: pytest.Config) -> Generator[None, int, int]:
    from orchestra.conductor.verification.levels import budget

    requested = yield
    if config.getoption("collectonly"):
        return requested
    lease = ExitStack()
    config.add_cleanup(lease.close)
    small = _small_run(config)
    lease.enter_context(budget.verification_slot("pytest", small=small))
    settings = budget.child_environment(os.environ)
    if small:
        settings[budget.WORKERS] = str(min(int(settings[budget.WORKERS]), _SMALL_WORKERS))
    lease.enter_context(budget.exported(settings))
    return min(requested, int(settings[budget.WORKERS]))

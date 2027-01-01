"""Direct `pytest -n auto` runs join the same queue as delivery."""

from __future__ import annotations

import json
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


def _limit_job_run(config: pytest.Config) -> None:
    """Refuse a wide run of a delivery job. The runs that an accepted run starts are free."""
    from orchestra.conductor.verification.levels import budget

    allowed = os.environ.get(budget.JOB_PYTEST_PATHS)
    if allowed is None or config.option.help or config.option.version:
        return
    builders: list[list[str]] = json.loads(allowed)
    start: Path = config.invocation_params.dir
    named = {os.path.relpath(start / argument, config.rootpath) for argument in config.args}
    if not _small_run(config) and not any(named == set(paths) for paths in builders):
        listed = "; ".join(" ".join(paths) for paths in builders) or "none"
        raise pytest.UsageError(
            f"this delivery job may run pytest only on 1 to {_SMALL_FILES} named test files or "
            f"nodes, or on the paths of a builder check ({listed}). The driver runs the affected "
            "tests after the job."
        )
    del os.environ[budget.JOB_PYTEST_PATHS]


def pytest_configure(config: pytest.Config) -> None:
    _limit_job_run(config)


@pytest.hookimpl(wrapper=True, optionalhook=True)
def pytest_xdist_auto_num_workers(config: pytest.Config) -> Generator[None, int, int]:
    from orchestra.conductor.verification.levels import budget

    _limit_job_run(config)
    requested = yield
    if config.getoption("collectonly"):
        return requested
    lease = ExitStack()
    config.add_cleanup(lease.close)
    small = _small_run(config) and not budget.inherited()
    lease.enter_context(budget.verification_slot("pytest", small=small))
    settings = budget.child_environment(os.environ)
    if small:
        settings[budget.WORKERS] = str(min(int(settings[budget.WORKERS]), _SMALL_WORKERS))
    lease.enter_context(budget.exported(settings))
    return min(requested, int(settings[budget.WORKERS]))

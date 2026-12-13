from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from subprocess import CompletedProcess

import pytest
from conftest import run_cli


@pytest.mark.parametrize("args", [("list",), ("get", "--id", "missing"), ("get", "--unknown")])
def test_fixture_matches_fresh_canon_process(
    store: Path, cli: Callable[..., CompletedProcess[str]], args: tuple[str, ...]
) -> None:
    actual = cli(*args)
    expected = run_cli(*args, root=store)
    assert actual.returncode == expected.returncode
    assert actual.stdout == expected.stdout
    assert actual.stderr == expected.stderr

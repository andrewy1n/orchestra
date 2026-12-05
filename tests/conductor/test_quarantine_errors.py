from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import pytest

from orchestra.canon.errors import StoreError
from orchestra.canon.project import StoreBindingError
from orchestra.canon.types import Record
from orchestra.canon.workspace import StoreNotReady
from orchestra.conductor.verification.levels.quarantine import quarantined_from


def _failing(error: Exception) -> Iterable[Record]:
    raise error


@pytest.mark.parametrize(
    "error", [StoreError("x"), StoreBindingError("x"), StoreNotReady(()), OSError("x")]
)
def test_store_read_error_applies_no_quarantine_and_warns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], error: Exception
) -> None:
    assert quarantined_from(tmp_path, lambda: _failing(error)) == frozenset()
    assert type(error).__name__ in capsys.readouterr().err


@pytest.mark.parametrize("error", [KeyError("x"), TypeError("x")])
def test_programming_error_is_raised(tmp_path: Path, error: Exception) -> None:
    with pytest.raises(type(error)):
        quarantined_from(tmp_path, lambda: _failing(error))

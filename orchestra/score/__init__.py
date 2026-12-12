from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from orchestra.score.planning.effort_rollup import effort_rollup

__all__ = ["effort_rollup"]


def __getattr__(name: str) -> object:
    if name == "effort_rollup":
        from orchestra.score.planning.effort_rollup import effort_rollup

        return effort_rollup
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

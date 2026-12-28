from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from datetime import datetime, timedelta, tzinfo
from itertools import count
from unittest.mock import patch

from dashboard.dev.seeds import SEEDED_AT, SERVED_AT


class FixedDatetime(datetime):
    @classmethod
    def now(cls, tz: tzinfo | None = None) -> datetime:
        return SERVED_AT.astimezone(tz)


@contextmanager
def seed_clock() -> Generator[None]:
    ticks = count()

    def now() -> str:
        return (SEEDED_AT + timedelta(seconds=next(ticks))).isoformat()

    with patch("orchestra.canon.record.now", now), patch("orchestra.canon.project.now", now):
        yield

"""Pytest plugin that gives coverage a private copy of ``sqlite3`` before any test runs."""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

from coverage import sqlitedb

# coverage opens its data file through the global sqlite3.connect, which tests may replace.
sqlitedb.__dict__["sqlite3"] = SimpleNamespace(
    **{name: getattr(sqlite3, name) for name in dir(sqlite3) if not name.startswith("__")}
)

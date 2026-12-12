from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
from typing import TypeVar

from orchestra.canon.types import Record


@dataclass
class TypedRecords:
    entries: dict[tuple[type[object], str], tuple[Record, object]] = field(
        default_factory=dict[tuple[type[object], str], tuple[Record, object]]
    )
    sealed: bool = False


T = TypeVar("T")

_cache: ContextVar[TypedRecords | None] = ContextVar("typed_records", default=None)


@contextmanager
def use_typed_records(cache: TypedRecords) -> Generator[None, None, None]:
    token = _cache.set(cache)
    try:
        yield
    finally:
        _cache.reset(token)


def cache_typed_record(
    result_type: type[T],
) -> Callable[[Callable[[Record], T]], Callable[[Record], T]]:
    def decorate(
        read: Callable[[Record], T],
    ) -> Callable[[Record], T]:
        @wraps(read)
        def cached(record: Record) -> T:
            cache = _cache.get()
            if cache is None:
                return read(record)
            key = (result_type, record["id"])
            entry = cache.entries.get(key)
            if entry is not None:
                original, value = entry
                if original is record and isinstance(value, result_type):
                    return value
                return read(record)
            value = read(record)
            if not cache.sealed:
                cache.entries[key] = (record, value)
            return value

        return cached

    return decorate

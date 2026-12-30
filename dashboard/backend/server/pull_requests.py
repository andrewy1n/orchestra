"""Pull request states read with ``gh`` off the request path."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Generic, Protocol, TypeVar

from dashboard.backend.shipped import ListingState
from orchestra.config.project_config import load_project_config
from orchestra.tools import RunFn, ToolError, run_subprocess
from orchestra.tools.github import GitHubGh
from orchestra.views.read.pull_requests import PullRequestListing

REUSE_SECONDS = 60.0
_log = logging.getLogger(__name__)


def _start_daemon(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="pull-requests", daemon=True).start()


class PullRequestCache:
    """The last ``gh pr list`` answer. A failed read replaces it with an empty one."""

    def __init__(
        self,
        root: Path,
        *,
        run: RunFn = run_subprocess,
        clock: Callable[[], float] = time.monotonic,
        start: Callable[[Callable[[], None]], None] = _start_daemon,
    ) -> None:
        self._root = root
        self._run = run
        self._clock = clock
        self._start = start
        self._lock = threading.Lock()
        self._answer: PullRequestListing = ()
        self._state: ListingState = "loading"
        self._answered_at: float | None = None
        self._refreshing = False

    def current(self) -> PullRequestListing:
        """Return the held answer without waiting, and start a refresh when it is old."""
        with self._lock:
            answer = self._answer
            due = not self._refreshing and (
                self._answered_at is None or self._clock() - self._answered_at >= REUSE_SECONDS
            )
            if due:
                self._refreshing = True
        if due:
            self._start(self._refresh)
        return answer

    def state(self) -> ListingState:
        """Tell whether the held answer comes from GitHub."""
        with self._lock:
            return self._state

    def _refresh(self) -> None:
        answer: PullRequestListing = ()
        state: ListingState = "unavailable"
        try:
            read = self._read()
            answer = read or ()
            state = "off" if read is None else "available"
        except ToolError as error:
            _log.warning("pull request states are unknown: %s", error)
        finally:
            with self._lock:
                self._answer = answer
                self._state = state
                self._answered_at = self._clock()
                self._refreshing = False

    def _read(self) -> PullRequestListing | None:
        """Return the listing, or None when the project does not land on GitHub."""
        config = load_project_config(self._root)
        if config.land_adapter != "github-pr":
            return None
        client = GitHubGh(self._root, adapter_config=config.land_config, run=self._run)
        return client.list_pull_requests()


class ReviewValue(Protocol):
    @property
    def ci_pending(self) -> bool: ...


T = TypeVar("T", bound=ReviewValue)


@dataclass(frozen=True)
class ReviewPace:
    refresh_seconds: float
    max_age_seconds: float


# One GitHub read takes up to 8 seconds, and an answer must last until the next read ends.
PENDING_PACE = ReviewPace(refresh_seconds=8.0, max_age_seconds=30.0)
SETTLED_PACE = ReviewPace(refresh_seconds=30.0, max_age_seconds=60.0)


@dataclass(frozen=True)
class ReviewRead(Generic[T]):
    value: T | None = None
    error: str | None = None


@dataclass
class _ReviewEntry(Generic[T]):
    read: Callable[[], T]
    started_at: float = float("-inf")
    answered_at: float | None = None
    answer: ReviewRead[T] = ReviewRead()
    refreshing: bool = False
    pace: ReviewPace = PENDING_PACE


class PhaseReviewCache(Generic[T]):
    """Share one background refresh per observed pull request."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        start: Callable[[Callable[[], None]], None] = _start_daemon,
    ) -> None:
        self._clock = clock
        self._start = start
        self._lock = threading.Lock()
        self._entries: dict[str, _ReviewEntry[T]] = {}
        self._version = 0

    def current(self, key: str, read: Callable[[], T]) -> ReviewRead[T]:
        with self._lock:
            entry = self._entries.setdefault(key, _ReviewEntry(read))
        return self._current(entry)

    def _current(self, entry: _ReviewEntry[T]) -> ReviewRead[T]:
        with self._lock:
            now = self._clock()
            answer = entry.answer
            if (
                entry.answered_at is not None
                and now - entry.answered_at >= entry.pace.max_age_seconds
            ):
                answer = ReviewRead[T](error="GitHub review data expired")
                if answer != entry.answer:
                    entry.answer = answer
                    self._version += 1
            due = not entry.refreshing and now - entry.started_at >= entry.pace.refresh_seconds
            if due:
                entry.started_at = now
                entry.refreshing = True
        if due:
            self._start(lambda: self._refresh(entry, now))
        return answer

    def _refresh(self, entry: _ReviewEntry[T], started: float) -> None:
        try:
            answer = ReviewRead(entry.read())
        except (ToolError, ValueError, OSError) as error:
            answer = ReviewRead[T](error=str(error))
        settled = answer.value is not None and not answer.value.ci_pending
        with self._lock:
            entry.pace = SETTLED_PACE if settled else PENDING_PACE
            if answer != entry.answer:
                self._version += 1
            entry.answer = answer
            entry.answered_at = started if answer.value is not None else None
            entry.refreshing = False

    def version(self, refresh: bool) -> str:
        if refresh:
            with self._lock:
                entries = tuple(self._entries.values())
            for entry in entries:
                self._current(entry)
        with self._lock:
            return f"review-{self._version}" if self._version else ""

"""Pull request states read with ``gh`` off the request path."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path

from orchestra.canon.project_config import ProjectConfigError, load_project_config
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

    def _refresh(self) -> None:
        answer: PullRequestListing = ()
        try:
            answer = self._read()
        except (ToolError, ProjectConfigError) as error:
            _log.warning("pull request states are unknown: %s", error)
        finally:
            with self._lock:
                self._answer = answer
                self._answered_at = self._clock()
                self._refreshing = False

    def _read(self) -> PullRequestListing:
        config = load_project_config(self._root)
        if config.land_adapter != "github-pr":
            return ()
        client = GitHubGh(self._root, adapter_config=config.land_config, run=self._run)
        return client.list_pull_requests()

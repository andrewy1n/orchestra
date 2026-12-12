"""Detached worktrees for replaying checks against a revision."""

from __future__ import annotations

import shutil
import tempfile
import threading
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from queue import Queue
from typing import Generic, TypeVar

from orchestra.tools import Git

_Job = TypeVar("_Job")
_Value = TypeVar("_Value")


@dataclass(frozen=True)
class Worker:
    tree: Path
    home: Path


def home_env(home: Path) -> dict[str, str]:
    """Environment that keeps a worker's home, cache and config off the real home."""
    root = str(home)
    return {
        "HOME": root,
        "USERPROFILE": root,
        "XDG_CACHE_HOME": str(home / ".cache"),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_DATA_HOME": str(home / ".local" / "share"),
        "XDG_STATE_HOME": str(home / ".local" / "state"),
    }


class WorkerPool:
    """Run jobs on detached worktrees, one worktree and home per worker.

    A single worker runs on the caller thread, in order. Each additional worker
    has its own thread, and that thread uses only its own worktree.
    """

    def __init__(self, workers: tuple[Worker, ...]) -> None:
        if not workers:
            raise ValueError("worker pool needs at least one worker")
        self.workers = workers
        self._queue: Queue[Callable[[Worker], None] | None] = Queue()
        self._threads: list[threading.Thread] = []
        if len(workers) == 1:
            return
        for index, worker in enumerate(workers):
            thread = threading.Thread(
                target=self._loop, args=(worker,), name=f"meta-sensitivity-{index}"
            )
            thread.start()
            self._threads.append(thread)

    def map(self, jobs: Sequence[_Job], run: Callable[[Worker, _Job], _Value]) -> list[_Value]:
        if len(self.workers) == 1:
            worker = self.workers[0]
            return [run(worker, job) for job in jobs]
        assignments: list[_Assignment[_Value]] = []
        for job in jobs:

            def run_job(worker: Worker, job: _Job = job) -> _Value:
                return run(worker, job)

            assignments.append(_assignment(run_job))
        for assignment in assignments:
            self._queue.put(assignment)
        return _collect(assignments)

    def map_budgeted(
        self,
        jobs: Sequence[_Job],
        run: Callable[[Worker, _Job, float], _Value],
        allowance: Callable[[], float | None],
    ) -> tuple[list[_Value], bool]:
        """Run jobs until ``allowance`` returns None.

        The bool is true when a job was left unstarted. With one worker, each
        job finishes before the next allowance check. With more workers, that
        check waits until a worker is free, so the limit stays on the wall clock.
        """
        if len(self.workers) == 1:
            worker = self.workers[0]
            results: list[_Value] = []
            for job in jobs:
                timeout = allowance()
                if timeout is None:
                    return results, True
                results.append(run(worker, job, timeout))
            return results, False
        free = threading.Semaphore(len(self.workers))
        assignments: list[_Assignment[_Value]] = []
        stopped = False
        for job in jobs:
            free.acquire()
            try:
                timeout = allowance()
            except BaseException:
                free.release()
                for assignment in assignments:
                    assignment.done.wait()
                raise
            if timeout is None:
                free.release()
                stopped = True
                break

            def run_job(worker: Worker, job: _Job = job, timeout: float = timeout) -> _Value:
                return run(worker, job, timeout)

            assignment = _assignment(run_job, release=free.release)
            assignments.append(assignment)
            self._queue.put(assignment)
        return _collect(assignments), stopped

    def close(self) -> None:
        for _ in self._threads:
            self._queue.put(None)
        for thread in self._threads:
            thread.join()

    def _loop(self, worker: Worker) -> None:
        while True:
            job = self._queue.get()
            if job is None:
                return
            job(worker)


@dataclass
class _Assignment(Generic[_Value]):
    run: Callable[[Worker], _Value]
    done: threading.Event
    held: list[_Value]
    release: Callable[[], None] | None = None
    error: BaseException | None = None

    def __call__(self, worker: Worker) -> None:
        try:
            self.held.append(self.run(worker))
        except BaseException as exc:
            self.error = exc
        finally:
            if self.release is not None:
                self.release()
            self.done.set()


def _assignment(
    run: Callable[[Worker], _Value], release: Callable[[], None] | None = None
) -> _Assignment[_Value]:
    return _Assignment(run, threading.Event(), [], release)


def _collect(assignments: Sequence[_Assignment[_Value]]) -> list[_Value]:
    for assignment in assignments:
        assignment.done.wait()
    for assignment in assignments:
        if assignment.error is not None:
            raise assignment.error
        assert assignment.held
    return [assignment.held[0] for assignment in assignments]


@contextmanager
def worker_pool(root: Path, revision: str, count: int) -> Generator[WorkerPool]:
    """Yield ``count`` detached worktrees at ``revision``, each with a private home."""
    if type(count) is not int or count < 1:
        raise ValueError("worker pool count must be a positive integer")
    git = Git(root)
    parent = Path(tempfile.mkdtemp(prefix="orchestra-meta-"))
    workers: list[Worker] = []
    pool: WorkerPool | None = None
    try:
        for index in range(count):
            tree = parent / f"wt-{index}"
            home = parent / f"home-{index}"
            home.mkdir()
            git.add_detached_worktree(tree, revision)
            workers.append(Worker(tree, home))
        pool = WorkerPool(tuple(workers))
        yield pool
    finally:
        if pool is not None:
            pool.close()
        for worker in workers:
            git.run("worktree", "remove", "--force", str(worker.tree))
        shutil.rmtree(parent, ignore_errors=True)
        git.run("worktree", "prune")


@contextmanager
def detached_worktree(root: Path, revision: str) -> Generator[Path]:
    git = Git(root)
    parent = Path(tempfile.mkdtemp(prefix="orchestra-meta-"))
    path = parent / "wt"
    try:
        git.add_detached_worktree(path, revision)
        yield path
    finally:
        git.run("worktree", "remove", "--force", str(path))
        shutil.rmtree(parent, ignore_errors=True)
        git.run("worktree", "prune")


@contextmanager
def base_worktree(root: Path, base: str, head: str = "HEAD") -> Generator[Path]:
    fork = Git(root).merge_base(base, head)
    with detached_worktree(root, fork) as path:
        yield path


def reset_worktree(path: Path) -> None:
    git = Git(path)
    git.run("checkout", "--", ".")
    git.run("clean", "-fd")


def reverse_apply(path: Path, patch: str) -> bool:
    return Git(path).run("apply", "-R", "--unidiff-zero", input=patch).returncode == 0

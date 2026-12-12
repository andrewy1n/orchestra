"""Detached worktrees for replaying checks against a revision."""

from __future__ import annotations

import shutil
import tempfile
import threading
from collections.abc import Callable, Generator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from queue import Queue
from typing import TypeVar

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

    A single worker runs on the caller thread, in order. With more workers, each
    thread is bound to one worker and uses only that worktree.
    """

    def __init__(self, workers: tuple[Worker, ...]) -> None:
        if not workers:
            raise ValueError("worker pool needs at least one worker")
        self.workers = workers
        self._unbound: Queue[Worker] = Queue()
        for worker in workers:
            self._unbound.put(worker)
        self._bound = threading.local()
        self._executor: ThreadPoolExecutor | None = (
            None
            if len(workers) == 1
            else ThreadPoolExecutor(
                max_workers=len(workers),
                thread_name_prefix="meta-sensitivity",
                initializer=self._bind,
            )
        )

    def _bind(self) -> None:
        self._bound.worker = self._unbound.get_nowait()

    def _on_bound_worker(self, run: Callable[[Worker], _Value]) -> _Value:
        worker: Worker = self._bound.worker
        return run(worker)

    def _submit(self, run: Callable[[Worker], _Value]) -> Future[_Value]:
        assert self._executor is not None
        return self._executor.submit(self._on_bound_worker, run)

    def map(self, jobs: Sequence[_Job], run: Callable[[Worker, _Job], _Value]) -> list[_Value]:
        if len(self.workers) == 1:
            worker = self.workers[0]
            return [run(worker, job) for job in jobs]
        futures: list[Future[_Value]] = []
        for job in jobs:

            def run_job(worker: Worker, job: _Job = job) -> _Value:
                return run(worker, job)

            futures.append(self._submit(run_job))
        return _collect(futures)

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
        futures: list[Future[_Value]] = []
        stopped = False
        for job in jobs:
            free.acquire()
            try:
                timeout = allowance()
            except BaseException:
                free.release()
                wait(futures)
                raise
            if timeout is None:
                free.release()
                stopped = True
                break

            def run_job(worker: Worker, job: _Job = job, timeout: float = timeout) -> _Value:
                return run(worker, job, timeout)

            future = self._submit(run_job)
            future.add_done_callback(lambda _done: free.release())
            futures.append(future)
        return _collect(futures), stopped

    def close(self) -> None:
        if self._executor is not None:
            self._executor.shutdown(wait=True)


def _collect(futures: Sequence[Future[_Value]]) -> list[_Value]:
    wait(futures)
    return [future.result() for future in futures]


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

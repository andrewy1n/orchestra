"""Run selected test groups on GitHub Actions through a temporary branch."""

from __future__ import annotations

import json
import math
import re
import secrets
import shutil
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.types import JsonValue
from orchestra.conductor.verification.runners.base import RunnerContext, RunnerEstimate
from orchestra.conductor.verification.runners.secrets_scan import run_secrets_scan
from orchestra.tools import Git
from orchestra.tools.errors import ToolError
from orchestra.tools.github import GitHubGh, GitHubJob, GitHubRun
from orchestra.tuner.plugins.work import GroupReport, RunnerReport, TestGroup, TestWork
from orchestra.tuner.selection.durations import (
    TestTimes,
    read_test_times,
    record_junit_text_reports,
)

BRANCH_PREFIX = "orchestra-remote/"
OLD_BRANCH_AGE_S = 6 * 3600
START_LIMIT_S = 300.0
POLL_INTERVAL_S = 10.0
MAX_POLL_FAILURES = 3
CALL_TIMEOUT_S = 60.0
CLEANUP_TIMEOUT_S = 15.0
RUN_LOOKUP_LIMIT_S = 20.0
RUN_LOOKUP_INTERVAL_S = 1.0
_WAITING_STATUSES = frozenset({"queued", "waiting", "pending", "requested"})
DEFAULT_MAX_GROUPS = 8
DEFAULT_WORKERS = 4
DEFAULT_OVERHEAD_S = 90.0
GROUP_SECONDS = 60.0
ARTIFACT_PREFIX = "result-"
_REPOSITORY = re.compile(r"[^/\s]+/[^/\s]+")


@dataclass(frozen=True)
class GitHubActionsConfig:
    workflow: str
    secrets_scan: tuple[str, ...]
    remote: str = "origin"
    repository: str | None = None
    max_groups: int = DEFAULT_MAX_GROUPS
    workers: int = DEFAULT_WORKERS
    overhead_s: float = DEFAULT_OVERHEAD_S


def parse_config(value: Mapping[str, object]) -> GitHubActionsConfig:
    allowed = {
        "workflow",
        "secrets_scan",
        "remote",
        "repository",
        "max_groups",
        "workers",
        "overhead_s",
    }
    extra = sorted(set(value) - allowed)
    if extra:
        raise ValueError(f"unknown github-actions config fields: {', '.join(extra)}")
    workflow = value.get("workflow")
    if not isinstance(workflow, str) or not workflow.strip():
        raise ValueError("github-actions config workflow must be non-empty text")
    raw_scan = value.get("secrets_scan")
    if not isinstance(raw_scan, list) or not raw_scan:
        raise ValueError("github-actions config secrets_scan must be a non-empty list")
    scan: list[str] = []
    for item in raw_scan:  # pyright: ignore[reportUnknownVariableType]  # JSON arrays are dynamic until this loop validates them.
        if not isinstance(item, str) or not item:
            raise ValueError("github-actions config secrets_scan must contain non-empty strings")
        scan.append(item)
    remote = value.get("remote", "origin")
    if not isinstance(remote, str) or not remote.strip():
        raise ValueError("github-actions config remote must be non-empty text")
    repository = value.get("repository")
    if repository is not None and (
        not isinstance(repository, str) or not _REPOSITORY.fullmatch(repository)
    ):
        raise ValueError("github-actions config repository must use owner/repository format")
    max_groups = _positive_int(value, "max_groups", DEFAULT_MAX_GROUPS)
    workers = _positive_int(value, "workers", DEFAULT_WORKERS)
    raw_overhead = value.get("overhead_s", DEFAULT_OVERHEAD_S)
    if isinstance(raw_overhead, bool) or not isinstance(raw_overhead, (int, float)):
        raise ValueError("github-actions config overhead_s must be a number")
    overhead = float(raw_overhead)
    if not math.isfinite(overhead) or overhead < 0:
        raise ValueError("github-actions config overhead_s must not be negative")
    return GitHubActionsConfig(
        workflow=workflow,
        secrets_scan=tuple(scan),
        remote=remote,
        repository=repository,
        max_groups=max_groups,
        workers=workers,
        overhead_s=overhead,
    )


def _positive_int(value: Mapping[str, object], key: str, default: int) -> int:
    raw = value.get(key, default)
    if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
        raise ValueError(f"github-actions config {key} must be a positive integer")
    return raw


def plan_remote_jobs(
    work: TestWork,
    seconds: Mapping[str, float],
    *,
    workers: int,
    max_groups: int,
) -> tuple[tuple[TestGroup, ...], ...]:
    files = _work_files(work)
    buckets = _assign_buckets(files, seconds, workers=workers, max_groups=max_groups)
    if not work.groups:
        return ()
    jobs: list[tuple[TestGroup, ...]] = []
    for bucket in buckets:
        selected = set(bucket)
        parts: list[TestGroup] = []
        for group in work.groups:
            part_files = tuple(path for path in group.files if path in selected)
            if part_files:
                parts.append(TestGroup(part_files, _part_argv(group, part_files)))
        if parts:
            jobs.append(tuple(parts))
    return tuple(jobs)


def _work_files(work: TestWork) -> tuple[str, ...]:
    grouped = tuple(dict.fromkeys(path for group in work.groups for path in group.files))
    if not work.groups:
        return tuple(work.files)
    extra = [path for path in work.files if path not in set(grouped)]
    if extra:
        return tuple([*grouped, *extra])
    return grouped


def _assign_buckets(
    files: Sequence[str],
    seconds: Mapping[str, float],
    *,
    workers: int,
    max_groups: int,
) -> tuple[tuple[str, ...], ...]:
    if not files:
        return ()
    total = sum(seconds.get(path, 1.0) for path in files) / max(1, workers)
    predicted_groups = max(1, math.ceil(total / GROUP_SECONDS)) if total > 0 else 1
    count = min(max_groups, predicted_groups, len(files))
    buckets: list[list[str]] = [[] for _ in range(count)]
    totals = [0.0] * count
    ordered = sorted(files, key=lambda path: (-seconds.get(path, 1.0), path))
    for path in ordered:
        index = min(range(count), key=lambda item: (totals[item], item))
        buckets[index].append(path)
        totals[index] += seconds.get(path, 1.0)
    return tuple(tuple(bucket) for bucket in buckets)


def _part_argv(group: TestGroup, files: Sequence[str]) -> tuple[str, ...]:
    members = set(group.files)
    argv: list[str] = []
    inserted = False
    for token in group.argv:
        if token in members:
            if not inserted:
                argv.extend(files)
                inserted = True
            continue
        argv.append(token)
    if not inserted:
        argv.extend(files)
    return tuple(argv)


@dataclass
class _RemoteHandle:
    context: RunnerContext
    config: GitHubActionsConfig
    branch: str
    directory: Path
    deadline: float | None
    jobs: tuple[tuple[TestGroup, ...], ...] = ()
    selected_groups: tuple[TestGroup, ...] = ()
    began_at: float = 0.0
    started_at: float = 0.0
    next_poll_at: float = 0.0
    poll_failures: int = 0
    run_number: int | None = None
    run_url: str = ""
    run_finished: bool = False
    cleaned: bool = False


@dataclass(frozen=True)
class _JobResult:
    remote_root: str
    run_s: float
    parts: tuple[GroupReport, ...]


class GitHubActionsRunner:
    """Check runner that runs selected test groups on GitHub Actions."""

    def __init__(
        self,
        git: Callable[[Path], Git] = Git,
        github: Callable[[Path], GitHubGh] = GitHubGh,
        *,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        start_limit_s: float = START_LIMIT_S,
        poll_interval_s: float = POLL_INTERVAL_S,
        max_poll_failures: int = MAX_POLL_FAILURES,
        call_timeout_s: float = CALL_TIMEOUT_S,
        run_lookup_limit_s: float = RUN_LOOKUP_LIMIT_S,
    ) -> None:
        self._git = git
        self._github = github
        self._clock = clock
        self._wall_clock = wall_clock
        self._start_limit_s = start_limit_s
        self._poll_interval_s = poll_interval_s
        self._max_poll_failures = max_poll_failures
        self._call_timeout_s = call_timeout_s
        self._run_lookup_limit_s = run_lookup_limit_s

    def _remaining_timeout(self, deadline: float | None) -> float | None:
        if deadline is None:
            return None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("github-actions check timed out")
        return remaining

    def _call_timeout(self, deadline: float | None) -> float:
        remaining = self._remaining_timeout(deadline)
        return self._call_timeout_s if remaining is None else min(self._call_timeout_s, remaining)

    def _check_deadline(self, deadline: float | None) -> None:
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError("github-actions check timed out")

    def _git_client(self, root: Path, *, timeout_s: float | None = None) -> Git:
        if self._git is Git:
            return Git(root, timeout=self._call_timeout_s if timeout_s is None else timeout_s)
        return self._git(root)

    def _github_client(
        self, root: Path, config: GitHubActionsConfig, *, timeout_s: float | None = None
    ) -> GitHubGh:
        if self._github is GitHubGh:
            adapter_config: Mapping[str, object] | None = (
                None if config.repository is None else {"repository": config.repository}
            )
            return GitHubGh(
                root,
                remote=config.remote,
                adapter_config=adapter_config,
                timeout=self._call_timeout_s if timeout_s is None else timeout_s,
            )
        return self._github(root)

    def estimate(self, context: RunnerContext) -> RunnerEstimate:
        try:
            config = parse_config(context.config)
        except (TypeError, ValueError) as error:
            return RunnerEstimate.unavailable(str(error))
        git = self._git_client(context.root)
        try:
            dirty = _worktree_dirty(git)
        except (ToolError, OSError) as error:
            return RunnerEstimate.unavailable(f"cannot check worktree: {error}")
        if dirty:
            return RunnerEstimate.unavailable("worktree has uncommitted or untracked changes")
        path = _times_path(context)
        try:
            times = read_test_times(path) if path is not None else TestTimes({}, {})
        except ValueError as error:
            return RunnerEstimate.unavailable(str(error))
        seconds = _seconds(times, _work_files(context.work))
        buckets = _assign_buckets(
            _work_files(context.work),
            seconds,
            workers=config.workers,
            max_groups=config.max_groups,
        )
        slowest = max(
            (sum(seconds.get(path, 1.0) for path in bucket) / config.workers for bucket in buckets),
            default=0.0,
        )
        return RunnerEstimate(
            queue_s=0.0,
            run_s=config.overhead_s + slowest,
            remote=True,
        )

    def start(self, context: RunnerContext, admit: Callable[[], None]) -> object:
        del admit
        config = parse_config(context.config)
        deadline = None if context.timeout_s <= 0 else time.monotonic() + context.timeout_s
        began_at = self._clock()

        def git() -> Git:
            return self._git_client(context.root, timeout_s=self._call_timeout(deadline))

        directory = Path(tempfile.mkdtemp(prefix="orchestra-remote-"))
        branch: str | None = None
        push_started = False
        dispatch_started = False
        try:
            self._cleanup_old_branches(git, config)
            self._check_deadline(deadline)
            if _worktree_dirty(git()):
                raise RuntimeError("worktree has uncommitted or untracked changes")
            task_commit = git().head()
            times = _read_times_or_default(_times_path(context))
            files = _work_files(context.work)
            seconds = _seconds(times, files)
            jobs = plan_remote_jobs(
                context.work,
                seconds,
                workers=config.workers,
                max_groups=config.max_groups,
            )
            if not jobs:
                raise RuntimeError("no selected test groups to run")
            message = json.dumps(
                {"groups": [[part.to_json() for part in job] for job in jobs]},
                sort_keys=True,
                separators=(",", ":"),
            )
            tree = git().tree_of(task_commit)
            commit = git().commit_tree(tree, task_commit, message)
            branch = _new_branch_name(self._wall_clock)
            git().create_branch(branch, commit)
            run_secrets_scan(
                git=git,
                root=context.root,
                revision=commit,
                task_commit=task_commit,
                remote=config.remote,
                command=config.secrets_scan,
                live_output=context.live_output,
                timeout_s=self._remaining_timeout(deadline),
            )
            self._check_deadline(deadline)
            push_git = git()
            push_started = True
            push_git.push(config.remote, branch)
            self._check_deadline(deadline)
            dispatch_github = self._github_client(
                context.root, config, timeout_s=self._call_timeout(deadline)
            )
            dispatch_started = True
            dispatch_github.dispatch_workflow(
                config.workflow,
                branch,
                {"groups": json.dumps(list(range(len(jobs))))},
            )
            return _RemoteHandle(
                context=context,
                config=config,
                branch=branch,
                directory=directory,
                deadline=deadline,
                jobs=jobs,
                selected_groups=context.work.groups,
                began_at=began_at,
                started_at=self._clock(),
            )
        except BaseException:
            self._cleanup_failed_start(
                context.root,
                config,
                branch,
                directory,
                push_started=push_started,
                dispatch_started=dispatch_started,
            )
            raise

    def poll(self, handle: object) -> bool:
        if not isinstance(handle, _RemoteHandle):
            raise TypeError("github-actions runner received an unknown handle")
        now = self._clock()
        if now < handle.next_poll_at:
            return False
        try:
            runs = self._check_github(handle).branch_runs(handle.config.workflow, handle.branch)
        except ToolError as error:
            handle.poll_failures += 1
            if handle.poll_failures > self._max_poll_failures:
                raise RuntimeError(f"GitHub request failed: {error}") from error
            handle.next_poll_at = now + self._poll_interval_s
            return False
        handle.poll_failures = 0
        handle.next_poll_at = now + self._poll_interval_s
        run: GitHubRun | None
        if handle.run_number is None:
            run = runs[0] if runs else None
            if run is None:
                if now - handle.started_at >= self._start_limit_s:
                    raise RuntimeError(
                        f"remote run did not start within {int(self._start_limit_s)}s"
                    )
                return False
            handle.run_number = run.number
            handle.run_url = run.url
        else:
            run = next((item for item in runs if item.number == handle.run_number), None)
            if run is None:
                raise RuntimeError(f"remote run {handle.run_number} is missing")
            if run.url:
                handle.run_url = run.url
        if run.status in _WAITING_STATUSES and now - handle.started_at >= self._start_limit_s:
            raise RuntimeError(f"remote run did not start within {int(self._start_limit_s)}s")
        if run.status != "completed":
            return False
        handle.run_finished = True
        if run.conclusion == "cancelled":
            raise RuntimeError("remote run was cancelled")
        if run.conclusion != "success":
            raise RuntimeError(_run_failure_cause(self._check_github(handle), run))
        return True

    def collect(self, handle: object) -> RunnerReport:
        if not isinstance(handle, _RemoteHandle):
            raise TypeError("github-actions runner received an unknown handle")
        try:
            if handle.run_number is None:
                raise RuntimeError("remote run has not started")
            results = self._download_results(handle)
            groups = _combine_results(handle, results)
            report = RunnerReport(
                groups=groups,
                run_s=max(0.0, self._clock() - handle.began_at),
                address=handle.run_url or None,
            )
            self._record_ci(handle, report)
            return report
        finally:
            self._cleanup(handle)

    def cancel(self, handle: object) -> None:
        if not isinstance(handle, _RemoteHandle):
            raise TypeError("github-actions runner received an unknown handle")
        try:
            if not handle.run_finished:
                self._stop_run(handle.context.root, handle.config, handle.branch, handle.run_number)
        finally:
            self._cleanup(handle)

    def _check_github(self, handle: _RemoteHandle) -> GitHubGh:
        return self._github_client(
            handle.context.root, handle.config, timeout_s=self._call_timeout(handle.deadline)
        )

    def _download_results(self, handle: _RemoteHandle) -> tuple[_JobResult, ...]:
        run_number = handle.run_number
        if run_number is None:
            raise RuntimeError("remote run has not started")
        artifacts = self._check_github(handle).run_artifacts(run_number)
        by_name = {artifact.name: artifact for artifact in artifacts}
        results: list[_JobResult] = []
        for index in range(len(handle.jobs)):
            name = f"{ARTIFACT_PREFIX}{index}"
            artifact = by_name.get(name)
            if artifact is None:
                raise RuntimeError(f"remote result artifact {name} is missing")
            if artifact.expired:
                raise RuntimeError(f"remote result artifact {name} is expired")
            target = handle.directory / f"artifact-{index}"
            target.mkdir(parents=True, exist_ok=True)
            self._check_github(handle).download_artifact(run_number, name, target)
            results.append(_read_result(target, index))
        return tuple(results)

    def _record_ci(self, handle: _RemoteHandle, report: RunnerReport) -> None:
        path = _times_path(handle.context)
        if path is None:
            return
        reports = [(group.junit, group.files) for group in report.groups if group.junit.strip()]
        if not reports:
            return
        try:
            record_junit_text_reports(path, reports, target="ci")
        except (OSError, ValueError):
            return

    def _cleanup_old_branches(self, git: Callable[[], Git], config: GitHubActionsConfig) -> None:
        now = self._wall_clock()
        client = git()
        try:
            remote_names = client.remote_branches(config.remote, BRANCH_PREFIX)
        except (ToolError, OSError, ValueError):
            remote_names = ()
        for name in remote_names:
            if not _branch_is_old(name, now):
                continue
            client = git()
            try:
                client.delete_remote_branch(config.remote, name)
            except (ToolError, OSError, ValueError):
                continue
        client = git()
        try:
            local_names = client.branches(BRANCH_PREFIX)
        except (ToolError, OSError, ValueError):
            local_names = ()
        for name in local_names:
            if not _branch_is_old(name, now):
                continue
            client = git()
            try:
                client.delete_branch(name)
            except (ToolError, OSError, ValueError):
                continue

    def _cleanup_failed_start(
        self,
        root: Path,
        config: GitHubActionsConfig,
        branch: str | None,
        directory: Path,
        *,
        push_started: bool,
        dispatch_started: bool,
    ) -> None:
        if branch is not None:
            git = self._git_client(root, timeout_s=CLEANUP_TIMEOUT_S)
            if dispatch_started:
                self._stop_run(root, config, branch)
            if push_started:
                with suppress(ToolError, OSError, ValueError):
                    git.delete_remote_branch(config.remote, branch)
            with suppress(ToolError, OSError, ValueError):
                git.delete_branch(branch)
        shutil.rmtree(directory, ignore_errors=True)

    def _stop_run(
        self, root: Path, config: GitHubActionsConfig, branch: str, run_number: int | None = None
    ) -> None:
        """Cancel the run of a branch, which GitHub can list some seconds after it accepts it."""
        github = self._github_client(root, config, timeout_s=CLEANUP_TIMEOUT_S)
        stop_at = time.monotonic() + self._run_lookup_limit_s
        while True:
            try:
                if run_number is None:
                    runs = github.branch_runs(config.workflow, branch)
                    if runs and runs[0].status == "completed":
                        return
                    run_number = runs[0].number if runs else None
                if run_number is not None:
                    github.cancel_run(run_number)
                    return
            except ToolError:
                run_number = None
            if time.monotonic() >= stop_at:
                return
            time.sleep(RUN_LOOKUP_INTERVAL_S)

    def _cleanup(self, handle: _RemoteHandle) -> None:
        if handle.cleaned:
            return
        handle.cleaned = True
        git = self._git_client(handle.context.root, timeout_s=CLEANUP_TIMEOUT_S)
        with suppress(ToolError, OSError, ValueError):
            git.delete_remote_branch(handle.config.remote, handle.branch)
        with suppress(ToolError, OSError, ValueError):
            git.delete_branch(handle.branch)
        shutil.rmtree(handle.directory, ignore_errors=True)


def _worktree_dirty(git: Git) -> bool:
    return bool(git.status_porcelain())


def _times_path(context: RunnerContext) -> Path | None:
    if context.times_path is not None:
        return context.times_path
    if context.work.times_path is not None:
        return Path(context.work.times_path)
    return None


def _read_times_or_default(path: Path | None) -> TestTimes:
    if path is None:
        return TestTimes({}, {})
    try:
        return read_test_times(path)
    except (OSError, ValueError):
        return TestTimes({}, {})


def _seconds(times: TestTimes, files: Sequence[str]) -> dict[str, float]:
    return {path: times.remote_seconds_of(path) for path in files}


def _new_branch_name(wall_clock: Callable[[], float]) -> str:
    return f"{BRANCH_PREFIX}{int(wall_clock())}-{secrets.token_hex(4)}"


def _branch_is_old(name: str, now: float) -> bool:
    if not name.startswith(BRANCH_PREFIX):
        return False
    stamp, separator, _rest = name[len(BRANCH_PREFIX) :].partition("-")
    if not separator or not stamp.isdigit():
        return False
    return now - int(stamp) > OLD_BRANCH_AGE_S


def _run_failure_cause(github: GitHubGh, run: GitHubRun) -> str:
    conclusion = run.conclusion or "unknown"
    if conclusion == "timed_out":
        return "remote run timed out"
    if conclusion in ("startup_failure", "action_required"):
        return f"remote run failed to start: {conclusion}"
    jobs: tuple[GitHubJob, ...]
    try:
        jobs = github.run_jobs(run.number)
    except ToolError:
        jobs = ()
    failed = [
        job.name for job in jobs if job.conclusion not in (None, "success", "neutral", "skipped")
    ]
    if failed:
        return f"remote job failed: {', '.join(failed)}"
    return f"remote run failed with conclusion {conclusion}"


def _read_result(target: Path, index: int) -> _JobResult:
    result_path = target / "result.json"
    if not result_path.is_file():
        raise RuntimeError(f"remote result for group {index} is missing")
    try:
        raw: JsonValue = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"remote result for group {index} is unreadable: {error}") from error
    if not isinstance(raw, dict):
        raise RuntimeError(f"remote result for group {index} is not a JSON object")
    error = raw.get("error")
    if isinstance(error, str):
        raise RuntimeError(f"remote runner failed: {error}")
    if raw.get("cancelled") is True:
        raise RuntimeError(f"remote worker for group {index} was cancelled")
    remote_root = raw.get("root")
    if not isinstance(remote_root, str) or not remote_root:
        raise RuntimeError(f"remote result for group {index} has no root")
    raw_run_s = raw.get("run_s")
    if (
        isinstance(raw_run_s, bool)
        or not isinstance(raw_run_s, (int, float))
        or not math.isfinite(float(raw_run_s))
        or float(raw_run_s) < 0
    ):
        raise RuntimeError(f"remote result for group {index} has no run time")
    raw_groups = raw.get("groups")
    if not isinstance(raw_groups, list):
        raise RuntimeError(f"remote result for group {index} has no groups")
    try:
        parts = tuple(GroupReport.from_json(item) for item in raw_groups)
    except (TypeError, ValueError) as parse_error:
        raise RuntimeError(
            f"remote result for group {index} is incomplete: {parse_error}"
        ) from parse_error
    return _JobResult(remote_root, float(raw_run_s), parts)


def _combine_results(
    handle: _RemoteHandle, results: Sequence[_JobResult]
) -> tuple[GroupReport, ...]:
    selected = handle.selected_groups
    file_group: dict[str, int] = {}
    for group_index, group in enumerate(selected):
        for path in group.files:
            if path in file_group:
                raise RuntimeError(f"selected test groups share the file {path}")
            file_group[path] = group_index
    parts_by_group: list[list[tuple[GroupReport, str]]] = [[] for _ in selected]
    seen: set[str] = set()
    for result in results:
        for part in result.parts:
            if part.exit_code >= 128 or part.exit_code < 0:
                raise RuntimeError(
                    f"remote test group exited with code {part.exit_code}, ended by a signal"
                )
            if not part.files:
                raise RuntimeError("remote result has a part with no test files")
            groups_hit: set[int] = set()
            for path in part.files:
                if path not in file_group:
                    raise RuntimeError(f"remote result names an unexpected file: {path}")
                if path in seen:
                    raise RuntimeError(f"remote result names the file more than once: {path}")
                seen.add(path)
                groups_hit.add(file_group[path])
            if len(groups_hit) != 1:
                raise RuntimeError("remote part spans more than one selected group")
            group_index = next(iter(groups_hit))
            parts_by_group[group_index].append((part, result.remote_root))
    combined: list[GroupReport] = []
    local_root = str(handle.context.root)
    for group_index, group in enumerate(selected):
        missing = [path for path in group.files if path not in seen]
        if missing:
            raise RuntimeError(f"remote result is missing test files: {', '.join(missing)}")
        parts = parts_by_group[group_index]
        if not parts:
            raise RuntimeError("remote result is missing a selected group")
        exit_code = next((part.exit_code for part, _root in parts if part.exit_code != 0), 0)
        output = "\n".join(
            text
            for text in (
                _replace_root(part.output, remote_root, local_root) for part, remote_root in parts
            )
            if text
        )
        junit = _combine_junit(
            tuple(_replace_root(part.junit, remote_root, local_root) for part, remote_root in parts)
        )
        combined.append(GroupReport(group.files, exit_code, output, junit))
    return tuple(combined)


def _replace_root(text: str, remote_root: str, local_root: str) -> str:
    if not text or not remote_root or remote_root == local_root:
        return text
    return text.replace(remote_root, local_root)


def _combine_junit(texts: Sequence[str]) -> str:
    nonempty = [text for text in texts if text.strip()]
    if not nonempty:
        return ""
    if len(nonempty) == 1:
        return nonempty[0]
    bodies: list[str] = []
    for text in nonempty:
        body = text.strip()
        if body.startswith("<?xml"):
            end = body.find("?>")
            if end >= 0:
                body = body[end + 2 :].lstrip()
        bodies.append(body)
    return "<testsuites>" + "".join(bodies) + "</testsuites>"

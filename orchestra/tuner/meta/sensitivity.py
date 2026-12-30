"""M4: revert one hunk at a time and micro-mutate changed lines to see whether tests notice.

Hunk and mutant cases run on a pool of at most four workers. Each worker has its
own detached worktree and temporary home. ``workers = 1`` runs the cases serially.
"""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.config.project_config import ProjectConfig
from orchestra.tools import Git
from orchestra.tuner.meta import hunk_kind
from orchestra.tuner.meta.advisory import require_advisory
from orchestra.tuner.meta.diff import ChangedFile, Hunk, changed_files, hunks
from orchestra.tuner.meta.diff_coverage import (
    DiffCoveragePlugin,
    Source,
    Stop,
    changed_sources,
)
from orchestra.tuner.meta.mutation import Mutation, apply_mutation, generate_mutations
from orchestra.tuner.meta.output import outcome, render, require_calibration
from orchestra.tuner.meta.runner import meta_runner
from orchestra.tuner.meta.targets import TargetSelection, select_test_targets
from orchestra.tuner.meta.testroots import is_test_path, test_roots
from orchestra.tuner.meta.worktree import (
    Worker,
    WorkerPool,
    home_env,
    reset_worktree,
    reverse_apply,
    worker_pool,
)
from orchestra.tuner.plugins.api import PluginContext
from orchestra.tuner.plugins.runner import run_file_cases
from orchestra.tuner.plugins.technique import TechniqueResult, Verdict

PLUGIN_ID = "meta-sensitivity"
MAX_WORKERS = 4
MAX_HUNKS = 15
MAX_MUTANTS = 20
MUTANT_BUDGET_SECONDS = 90.0
TEST_TIMEOUT_SECONDS = 60.0
BASELINE_TIMEOUT_SECONDS = 180.0
TOTAL_BUDGET_SECONDS = 1500.0
OUT_OF_TIME = "overall time budget exhausted"
MUTATION_DOMAINS = ("guard-security", "api-data")
SKIPPED_DOMAIN = "refactor"

NOTICED = "noticed"
NOT_NOTICED = "not_noticed"
INCONCLUSIVE = "inconclusive"
KILLED = "killed"
SURVIVED = "survived"
_INERT_KINDS = (
    hunk_kind.COMMENT,
    hunk_kind.DOCSTRING,
    hunk_kind.IMPORT,
    hunk_kind.ANNOTATION,
)
_Job = TypeVar("_Job")
_Value = TypeVar("_Value")


@dataclass(frozen=True)
class _Observation:
    outcomes: dict[str, str]
    failure: str | None = None


@dataclass(frozen=True)
class _Label:
    label: str
    reason: str = ""


@dataclass(frozen=True)
class _HunkResult:
    path: str
    start: int
    end: int
    label: _Label

    @property
    def location(self) -> str:
        span = str(self.start) if self.end <= self.start else f"{self.start}-{self.end}"
        return f"{self.path}:{span}"

    def to_json(self) -> JsonObject:
        entry: JsonObject = {
            "location": self.location,
            "start": self.start,
            "end": self.end,
            "label": self.label.label,
        }
        if self.label.reason:
            entry["reason"] = self.label.reason
        return entry


@dataclass(frozen=True)
class _MutantResult:
    mutation: Mutation
    status: str
    reason: str = ""

    def to_json(self) -> JsonObject:
        entry: JsonObject = {
            "location": f"{self.mutation.path}:{self.mutation.line}",
            "old": self.mutation.old,
            "new": self.mutation.new,
            "status": self.status,
        }
        if self.reason:
            entry["reason"] = self.reason
        return entry


@dataclass(frozen=True)
class _MutationRun:
    results: tuple[_MutantResult, ...]
    candidates: int
    planned: int
    capped: bool
    budget_exhausted: bool
    coverage: str


class _Session:
    def __init__(
        self,
        pool: WorkerPool,
        root: Path,
        changes: Sequence[ChangedFile],
        roots: Sequence[str],
        runner: Sequence[str],
        baseline_timeout: float,
        deadline: float,
        clock: Callable[[], float],
    ) -> None:
        self.deadline = deadline
        self._pool = pool
        self._clock = clock
        self._root = root
        self._roots = roots
        self._changes = changes
        self._runner = runner
        self._baseline_timeout = baseline_timeout
        self._selections: dict[str, TargetSelection] = {}
        self._baselines: dict[tuple[str, ...], _Observation] = {}
        self._lock = threading.Lock()
        # Checkout and apply share the repository lock, so one worker mutates a tree at a time.
        self._git = threading.Lock()

    def targets(self, path: str) -> tuple[str, ...]:
        return self.selection(path).files

    def selection(self, path: str) -> TargetSelection:
        with self._lock:
            cached = self._selections.get(path)
        if cached is not None:
            return cached
        selected = select_test_targets(
            self._root, self._changes, [path], self._roots, related_diffed_only=True
        )
        with self._lock:
            return self._selections.setdefault(path, selected)

    def selections(self) -> dict[str, TargetSelection]:
        with self._lock:
            return dict(self._selections)

    def remaining(self) -> float:
        return self.deadline - self._clock()

    def map(self, jobs: Sequence[_Job], run: Callable[[Worker, _Job], _Value]) -> list[_Value]:
        return self._pool.map(jobs, run)

    def map_budgeted(
        self,
        jobs: Sequence[_Job],
        run: Callable[[Worker, _Job, float], _Value],
        allowance: Callable[[], float | None],
    ) -> tuple[list[_Value], bool]:
        return self._pool.map_budgeted(jobs, run, allowance)

    def source_tree(self) -> Path:
        worker = self._pool.workers[0]
        self.reset(worker)
        return worker.tree

    def reset(self, worker: Worker) -> None:
        with self._git:
            reset_worktree(worker.tree)

    @contextmanager
    def editing(self, worker: Worker) -> Generator[Path]:
        with self._git:
            reset_worktree(worker.tree)
            yield worker.tree

    def measure_baselines(self, paths: Sequence[str]) -> None:
        missing: list[tuple[str, ...]] = []
        seen: set[tuple[str, ...]] = set()
        for path in paths:
            targets = self.targets(path)
            if not targets or targets in seen:
                continue
            with self._lock:
                cached = targets in self._baselines
            if cached:
                continue
            seen.add(targets)
            missing.append(targets)
        if not missing:
            return
        measured = self._pool.map(missing, self._measure)
        with self._lock:
            for targets, observation in zip(missing, measured, strict=True):
                self._baselines[targets] = observation

    def _measure(self, worker: Worker, targets: tuple[str, ...]) -> _Observation:
        self.reset(worker)
        limit = min(self._baseline_timeout, self.remaining())
        if limit <= 0:
            return _Observation({}, OUT_OF_TIME)
        return _observe(worker.tree, targets, self._runner, limit, worker.home)

    def judge(self, path: str, timeout: float, worker: Worker) -> _Label:
        targets = self.targets(path)
        if not targets:
            return _Label(INCONCLUSIVE, "no tests found for this file")
        if self.remaining() <= 0:
            return _Label(INCONCLUSIVE, OUT_OF_TIME)
        with self._lock:
            base = self._baselines.get(targets)
        if base is None:
            return _Label(INCONCLUSIVE, OUT_OF_TIME)
        if base.failure is not None:
            return _Label(
                INCONCLUSIVE,
                f"baseline run: {base.failure} ({len(targets)} test files, "
                f"limit {self._baseline_timeout:g}s)",
            )
        passing = [node for node, state in base.outcomes.items() if state == "passed"]
        if not passing:
            return _Label(INCONCLUSIVE, "no targeted test passes at head")
        observed = _observe(
            worker.tree,
            targets,
            self._runner,
            min(timeout, self.remaining()),
            worker.home,
        )
        if observed.failure is not None:
            return _Label(INCONCLUSIVE, observed.failure)
        if any(observed.outcomes.get(node) == "assertion_failed" for node in passing):
            return _Label(NOTICED)
        if any(
            state == "errored" and base.outcomes.get(node) != "errored"
            for node, state in observed.outcomes.items()
        ):
            return _Label(INCONCLUSIVE, "import, collection or setup error")
        if all(observed.outcomes.get(node) == "passed" for node in passing):
            return _Label(NOT_NOTICED)
        return _Label(INCONCLUSIVE, "a passing test did not run")


class SensitivityPlugin:
    plugin_id: str = PLUGIN_ID
    requires_calibration: bool = True

    def __init__(
        self,
        *,
        max_hunks: int = MAX_HUNKS,
        max_mutants: int = MAX_MUTANTS,
        budget_seconds: float = MUTANT_BUDGET_SECONDS,
        test_timeout: float = TEST_TIMEOUT_SECONDS,
        baseline_timeout: float = BASELINE_TIMEOUT_SECONDS,
        total_seconds: float = TOTAL_BUDGET_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        coverage: DiffCoveragePlugin | None = None,
    ) -> None:
        self._max_hunks = max_hunks
        self._max_mutants = max_mutants
        self._budget = budget_seconds
        self._test_timeout = test_timeout
        self._baseline_timeout = baseline_timeout
        self._total = total_seconds
        self._clock = clock
        self._coverage = DiffCoveragePlugin() if coverage is None else coverage

    def validate_config(self, config: ProjectConfig) -> None:
        meta_runner(config)
        _worker_count(config)
        require_advisory(config, "meta-sensitivity")

    def execution_definition(self, config: ProjectConfig) -> JsonObject:
        return {
            "runner_argv": list(meta_runner(config)),
            "workers": _worker_count(config),
            "max_hunks": self._max_hunks,
            "max_mutants": self._max_mutants,
            "budget_seconds": self._budget,
            "test_timeout_seconds": self._test_timeout,
            "baseline_timeout_seconds": self._baseline_timeout,
            "total_budget_seconds": self._total,
        }

    def validate_result(self, result: TechniqueResult) -> None:
        output = result.output
        survivors = output.get("survivors", [])
        not_noticed = output.get("not_noticed", [])
        if not isinstance(survivors, list) or not isinstance(not_noticed, list):
            raise ValueError("meta-sensitivity output must list survivors and not_noticed hunks")
        if not isinstance(output.get("by_file", {}), dict):
            raise ValueError("meta-sensitivity output must group results by file")
        flagged = bool(survivors or not_noticed)
        if result.verdict == "fail" and not flagged:
            raise ValueError("meta-sensitivity fails only with survivors or not_noticed hunks")
        if result.verdict == "pass" and flagged:
            raise ValueError("meta-sensitivity passes only without survivors or not_noticed hunks")

    def run(self, config: ProjectConfig, context: PluginContext) -> TechniqueResult:
        require_calibration(context)
        if context.domain == SKIPPED_DOMAIN:
            return _result("skip", context, "the refactor domain skips sensitivity checks")
        runner = list(meta_runner(config))
        workers = _worker_count(config)
        if not runner:
            return _result("skip", context, "no test runner is configured")
        changes = changed_files(context.root, context.base_revision, context.phase_head)
        roots = test_roots(context.root, context.phase_head)
        paths = [
            change.path
            for change in changes
            if change.path.endswith(".py") and not is_test_path(change.path, roots)
        ]
        candidates, skipped = self._candidate_hunks(context, paths)
        if not candidates:
            return _result("pass", context, "no source hunks to revert", skipped=skipped)
        with worker_pool(context.root, context.phase_head, workers) as pool:
            session = _Session(
                pool,
                context.root,
                changes,
                roots,
                runner,
                self._baseline_timeout,
                self._clock() + self._total,
                self._clock,
            )
            if not any(session.targets(path) for path in sorted({h.path for h in candidates})):
                return _result("skip", context, "no tests found for the changed surface")
            examined = candidates[: self._max_hunks]
            session.measure_baselines(sorted({hunk.path for hunk in examined}))

            def on_hunk(worker: Worker, hunk: Hunk) -> _HunkResult:
                return self._label(worker, session, hunk)

            labelled = session.map(examined, on_hunk)
            mutation = self._mutate(config, context, session, changes)
            selections = session.selections()
        return self._finish(context, candidates, labelled, skipped, mutation, selections)

    def _candidate_hunks(
        self, context: PluginContext, paths: Sequence[str]
    ) -> tuple[list[Hunk], dict[str, int]]:
        skipped: dict[str, int] = {kind: 0 for kind in _INERT_KINDS}
        if not paths:
            return [], skipped
        git = Git(context.root)
        heads: dict[str, str | None] = {}
        kept: list[Hunk] = []
        for hunk in hunks(context.root, context.base_revision, context.phase_head, paths):
            if hunk.path not in heads:
                data = git.show_bytes(context.phase_head, hunk.path)
                heads[hunk.path] = None if data is None else data.decode("utf-8", errors="replace")
            head_text = heads[hunk.path]
            kind = None if head_text is None else hunk_kind.inert_kind(head_text, hunk)
            if kind is None:
                kept.append(hunk)
            else:
                skipped[kind] += 1
        kept.sort(key=lambda hunk: (not hunk_kind.is_control_flow(hunk), hunk.path, hunk.new_start))
        return kept, skipped

    def _label(self, worker: Worker, session: _Session, hunk: Hunk) -> _HunkResult:
        end = hunk.new_start if hunk.new_count == 0 else hunk.new_start + hunk.new_count - 1
        with session.editing(worker) as tree:
            applied = reverse_apply(tree, hunk.patch)
        if applied:
            label = session.judge(hunk.path, self._test_timeout, worker)
        else:
            label = _Label(INCONCLUSIVE, "hunk does not revert cleanly")
        return _HunkResult(hunk.path, hunk.new_start, end, label)

    def _mutate(
        self,
        config: ProjectConfig,
        context: PluginContext,
        session: _Session,
        changes: Sequence[ChangedFile],
    ) -> _MutationRun | None:
        if context.domain not in MUTATION_DOMAINS:
            return None
        sources = changed_sources(context, changes)
        lines, coverage = self._covered_lines(config, context, session, changes, sources)
        deadline = min(self._clock() + self._budget, session.deadline)
        tree = session.source_tree()
        groups = [
            generate_mutations(path, (tree / path).read_bytes(), lines[path])
            for path in sorted(sources)
        ]
        candidates = [
            mutation
            for group in itertools.zip_longest(*groups)
            for mutation in group
            if mutation is not None
        ]
        planned_mutations = candidates[: self._max_mutants]
        session.measure_baselines(sorted({item.path for item in planned_mutations}))

        def allowance() -> float | None:
            now = self._clock()
            if now >= deadline:
                return None
            return min(self._test_timeout, deadline - now)

        def on_mutant(worker: Worker, mutation: Mutation, timeout: float) -> _MutantResult:
            return self._run_mutant(session, worker, mutation, timeout)

        results, exhausted = session.map_budgeted(planned_mutations, on_mutant, allowance)
        planned = min(len(candidates), self._max_mutants)
        return _MutationRun(
            tuple(results), len(candidates), planned, len(candidates) > planned, exhausted, coverage
        )

    def _run_mutant(
        self, session: _Session, worker: Worker, mutation: Mutation, timeout: float
    ) -> _MutantResult:
        with session.editing(worker) as tree:
            target = tree / mutation.path
            target.write_bytes(apply_mutation(target.read_bytes(), mutation))
        label = session.judge(mutation.path, timeout, worker)
        status = {NOTICED: KILLED, NOT_NOTICED: SURVIVED}.get(label.label, INCONCLUSIVE)
        return _MutantResult(mutation, status, label.reason)

    def _covered_lines(
        self,
        config: ProjectConfig,
        context: PluginContext,
        session: _Session,
        changes: Sequence[ChangedFile],
        sources: dict[str, Source],
    ) -> tuple[dict[str, frozenset[int]], str]:
        changed = {path: source.added_executable for path, source in sources.items()}
        if not sources:
            return changed, "not needed"
        measured = self._coverage.measure(
            config,
            context,
            changes,
            sorted(sources),
            max(min(self._budget, session.remaining()), 0.001),
        )
        if isinstance(measured, Stop):
            return changed, f"unavailable, mutating all changed lines: {measured.reason}"
        covered = {
            path: lines & measured[path].executed_lines if path in measured else frozenset[int]()
            for path, lines in changed.items()
        }
        return covered, "measured"

    def _finish(
        self,
        context: PluginContext,
        candidates: Sequence[Hunk],
        labelled: Sequence[_HunkResult],
        skipped: dict[str, int],
        mutation: _MutationRun | None,
        selections: dict[str, TargetSelection],
    ) -> TechniqueResult:
        mutants = sorted(
            () if mutation is None else mutation.results,
            key=lambda item: (item.mutation.path, item.mutation.line, item.mutation.new),
        )
        labelled = sorted(labelled, key=lambda item: (item.path, item.start))
        not_noticed = [item for item in labelled if item.label.label == NOT_NOTICED]
        survivors = [item for item in mutants if item.status == SURVIVED]
        counts = {
            label: sum(1 for item in labelled if item.label.label == label)
            for label in (NOTICED, NOT_NOTICED, INCONCLUSIVE)
        }
        by_file: dict[str, JsonObject] = {}
        for hunk in labelled:
            entry = by_file.setdefault(hunk.path, _file_entry())
            _items(entry, "hunks").append(hunk.to_json())
        for mutant in mutants:
            entry = by_file.setdefault(mutant.mutation.path, _file_entry())
            _items(entry, "mutants").append(mutant.to_json())
            if mutant.status == SURVIVED:
                _items(entry, "survivors").append(mutant.mutation.describe())
        payload: JsonObject = {
            "by_file": {path: by_file[path] for path in sorted(by_file)},
            "not_noticed": [item.location for item in not_noticed],
            "survivors": [item.mutation.describe() for item in survivors],
            "hunk_counts": {**counts},
            "hunks_total": len(candidates),
            "hunks_examined": len(labelled),
            "hunks_capped": len(candidates) > len(labelled),
            "skipped_hunks": {**skipped},
            "mutation": _mutation_json(mutation, self._max_mutants, self._budget),
            "test_selection": {
                path: {"selected": len(item.files), "dropped": item.dropped}
                for path, item in sorted(selections.items())
            },
        }
        summary = _summary(
            counts, len(candidates), len(labelled), mutation, survivors, self._budget
        )
        dropped = sum(item.dropped for item in selections.values())
        if dropped:
            summary += f"; {dropped} candidate test files dropped by the per-file selection cap"
        verdict: Verdict = "fail" if not_noticed or survivors else "pass"
        result = outcome(verdict, PLUGIN_ID, context, summary, payload)
        result.output["rendered"] = render(result.output)
        return result


def _worker_count(config: ProjectConfig) -> int:
    value = config.verify_config.get(PLUGIN_ID, {}).get("workers", MAX_WORKERS)
    if type(value) is not int or not 1 <= value <= MAX_WORKERS:
        raise ValueError(f"[verify.{PLUGIN_ID}].workers must be an integer from 1 to {MAX_WORKERS}")
    return value


def _observe(
    tree: Path, targets: Sequence[str], runner: Sequence[str], timeout: float, home: Path
) -> _Observation:
    deadline = time.monotonic() + timeout
    outcomes: dict[str, str] = {}
    env = home_env(home)
    for target in targets:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return _Observation(outcomes, "timeout")
        run = run_file_cases(tree, target, runner, remaining, env=env)
        if run.timed_out:
            return _Observation(outcomes, "timeout")
        if not run.report_written:
            return _Observation(outcomes, "runner wrote no report")
        for node, state in run.outcomes.items():
            if outcomes.get(node, "passed") == "passed":
                outcomes[node] = state
    return _Observation(outcomes)


def _file_entry() -> JsonObject:
    return {"hunks": [], "mutants": [], "survivors": []}


def _items(entry: JsonObject, key: str) -> list[JsonValue]:
    value = entry[key]
    if not isinstance(value, list):
        raise ValueError(f"{key} must be a list")
    return value


def _mutation_json(mutation: _MutationRun | None, limit: int, budget: float) -> JsonObject:
    if mutation is None:
        return {"enabled": False}
    return {
        "enabled": True,
        "coverage": mutation.coverage,
        "candidates": mutation.candidates,
        "planned": mutation.planned,
        "run": len(mutation.results),
        "max_mutants": limit,
        "capped": mutation.capped,
        "budget_seconds": budget,
        "budget_exhausted": mutation.budget_exhausted,
    }


def _summary(
    counts: dict[str, int],
    total: int,
    examined: int,
    mutation: _MutationRun | None,
    survivors: Sequence[_MutantResult],
    budget: float,
) -> str:
    parts = [
        f"{counts[NOTICED]}/{examined} hunks noticed, {counts[NOT_NOTICED]} not noticed, "
        f"{counts[INCONCLUSIVE]} inconclusive"
    ]
    if examined < total:
        parts.append(f"{total - examined} hunks over the cap were not run")
    if mutation is not None:
        killed = sum(1 for item in mutation.results if item.status == KILLED)
        parts.append(f"{killed}/{len(mutation.results)} mutants killed, {len(survivors)} survived")
        if mutation.budget_exhausted:
            parts.append(
                f"mutation budget of {budget:g}s exhausted after {len(mutation.results)} "
                f"of {mutation.planned} mutants"
            )
    return "; ".join(parts)


def _result(
    verdict: Verdict,
    context: PluginContext,
    summary: str,
    *,
    skipped: dict[str, int] | None = None,
) -> TechniqueResult:
    payload: JsonObject = {
        "by_file": {},
        "not_noticed": [],
        "survivors": [],
        "skipped_hunks": {} if skipped is None else {**skipped},
    }
    return outcome(verdict, PLUGIN_ID, context, summary, payload)

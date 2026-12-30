from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from functools import cache
from pathlib import Path
from statistics import median

from orchestra.canon.types import JsonObject, Record
from orchestra.config.project_config import ProjectConfig
from orchestra.tools import Git
from orchestra.tuner.catalog import paths_in_scope, select_checks
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE
from orchestra.tuner.evidence.records import CheckResult, LevelRun, read_level_run


@dataclass(frozen=True)
class CheckStats:
    runs: int
    median_s: float | None
    total_s: float | None
    fail_rate: float | None
    flake_rate: float | None
    catch_rate: float | None
    blocking_failures: int
    caught: int
    unresolved: int

    def to_json(self) -> JsonObject:
        return asdict(self)


@dataclass(frozen=True)
class _Catches:
    blocking_failures: int
    caught: int
    unresolved: int


def check_stats(
    records: Iterable[Record], config: ProjectConfig, root: Path
) -> dict[str, CheckStats]:
    by_check: dict[str, list[LevelRun]] = {}
    for run in level_runs(records):
        by_check.setdefault(run.check, []).append(run)
    history = _History(root)
    blocking = _blocking(config)
    found: dict[str, CheckStats] = {}
    for check_id, runs in sorted(by_check.items()):
        counted = [run for run in runs if run.result != "skip" and not run.reused]
        spec = config.checks.get(check_id)
        catches = (
            _Catches(0, 0, 0)
            if spec is None
            else history.catches(counted, spec.scope, blocking.get(check_id, frozenset()))
        )
        found[check_id] = _summary(counted, catches)
    return found


def level_runs(records: Iterable[Record]) -> list[LevelRun]:
    ordered = sorted(
        (
            (_write_order(record), record)
            for record in records
            if record["record_type"] == CHECK_RUN_TYPE
        ),
        key=lambda pair: pair[0],
    )
    read = (read_level_run(record, write_order) for write_order, record in ordered)
    return [run for run in read if run is not None]


def _write_order(record: Record) -> int:
    derived = record.get("derived")
    if derived is None or "write_order" not in derived:
        raise ValueError(f"record {record['id']} has no write order")
    return derived["write_order"]


def _blocking(config: ProjectConfig) -> dict[str, frozenset[str]]:
    triggers: dict[str, set[str]] = {}
    for trigger in {level.trigger for level in config.levels.values()}:
        for selected in select_checks(config, trigger):
            if selected.gate == "block":
                triggers.setdefault(selected.check.id, set()).add(trigger)
    return {check_id: frozenset(found) for check_id, found in triggers.items()}


def flaky_revisions(runs: Sequence[LevelRun], *, include_retries: bool = True) -> set[str]:
    results: dict[str, set[CheckResult]] = {}
    flaky: set[str] = set()
    for run in runs:
        results.setdefault(run.revision, set()).add(run.result)
        if include_retries and run.result == "pass" and run.flaky:
            flaky.add(run.revision)
    flaky.update(revision for revision, outcomes in results.items() if {"pass", "fail"} <= outcomes)
    return flaky


def _summary(runs: Sequence[LevelRun], catches: _Catches) -> CheckStats:
    durations = [run.duration_s for run in runs if run.duration_s is not None]
    mixed = flaky_revisions(runs, include_retries=False)
    flaky = sum((run.result == "pass" and run.flaky) or run.revision in mixed for run in runs)
    return CheckStats(
        runs=len(runs),
        median_s=median(durations) if durations else None,
        total_s=sum(durations) if durations else None,
        fail_rate=_rate(sum(run.result == "fail" for run in runs), len(runs)),
        flake_rate=_rate(flaky, len(runs)),
        catch_rate=_rate(catches.caught, catches.blocking_failures),
        blocking_failures=catches.blocking_failures,
        caught=catches.caught,
        unresolved=catches.unresolved,
    )


def _rate(part: int, whole: int) -> float | None:
    return part / whole if whole else None


class _History:
    def __init__(self, root: Path) -> None:
        git = Git(root)

        def changed(commit: str) -> tuple[str, ...]:
            return git.changed_paths(f"{commit}^1", commit)

        def between(old: str, new: str) -> tuple[str, ...]:
            return tuple(git.text("rev-list", "--ancestry-path", f"{old}..{new}").split())

        self._resolve = cache(git.resolve)
        self._changed = cache(changed)
        self._between = cache(between)

    def catches(
        self, runs: Sequence[LevelRun], scope: tuple[str, ...], triggers: frozenset[str]
    ) -> _Catches:
        waiting: dict[str, list[str]] = {}
        failures = caught = unresolved = 0
        for run in runs:
            if run.result == "fail" and run.trigger in triggers:
                failures += 1
                waiting.setdefault(run.subject, []).append(run.revision)
            elif run.result == "pass":
                for failed in waiting.pop(run.subject, []):
                    old, new = self._resolve(failed), self._resolve(run.revision)
                    if old is None or new is None:
                        unresolved += 1
                    elif self._touched(old, new, scope):
                        caught += 1
        return _Catches(failures, caught, unresolved)

    def _touched(self, old: str, new: str, scope: tuple[str, ...]) -> bool:
        return any(
            paths_in_scope(scope, self._changed(commit)) for commit in self._between(old, new)
        )

"""Ordered queue state shared by the CLI and worker."""

from __future__ import annotations

import fcntl
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.lifecycle import LIVE_STAGED_STATES
from orchestra.canon.types import JsonObject
from orchestra.canon.workspace import Workspace
from orchestra.conductor.landing.landing import is_milestone_branch, phase_place
from orchestra.score.planning.phase import current_phase_model
from orchestra.score.planning.phase_contract import outline_problems
from orchestra.stage.deliver import job, milestone
from orchestra.tools import Git


def directory(repo: Path) -> Path:
    return Git(repo).common_dir() / "orchestra" / "queue"


@dataclass
class State:
    items: list[JsonObject]
    finished: int
    environment: JsonObject


def state(root: Path) -> State:
    raw = job.read_json_object(root / "queue.json")
    if raw is None:
        return State([], 0, {})
    entries = raw.get("items")
    finished = raw.get("finished", 0)
    environment = raw.get("environment", {})
    if (
        not isinstance(entries, list)
        or type(finished) is not int
        or not isinstance(environment, dict)
    ):
        raise ValueError("invalid queue state")
    result: list[JsonObject] = []
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("slug"), str)
            or entry.get("kind") not in ("phase", "milestone")
            or entry.get("status") not in ("pending", "running", "done", "stopped")
            or type(entry.get("crashes")) is not int
        ):
            raise ValueError("invalid queue item")
        result.append(entry)
    return State(result, finished, environment)


def items(root: Path) -> list[JsonObject]:
    return state(root).items


@contextmanager
def transaction(root: Path) -> Generator[State]:
    root.mkdir(parents=True, exist_ok=True)
    with (root / "queue.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = state(root)
        finished = {key(item) for item in current.items if item["status"] in ("done", "stopped")}
        yield current
        newly_finished = sum(
            item["status"] in ("done", "stopped") and key(item) not in finished
            for item in current.items
        )
        job.write_json(
            root / "queue.json",
            {
                "items": list(current.items),
                "finished": current.finished + newly_finished,
                "environment": current.environment,
            },
        )


@contextmanager
def edit(root: Path) -> Generator[list[JsonObject]]:
    with transaction(root) as current:
        yield current.items


def key(item: JsonObject) -> tuple[str, str]:
    return str(item["kind"]), str(item["slug"])


def add(
    workspace: Workspace,
    repo: Path,
    slug: str,
    *,
    phase: bool = False,
    position: int | None = None,
) -> JsonObject:
    if not slug or slug in {".", ".."} or "/" in slug or "\\" in slug:
        raise ValueError(f"invalid slug {slug!r}")
    records = workspace.open().records()
    if phase:
        current = current_phase_model(slug, records)
        if current is None or current.record["lifecycle_state"] not in LIVE_STAGED_STATES:
            raise ValueError(f"no live phase named {slug!r}")
        if current.milestone is not None:
            raise ValueError(f"{slug!r} must be a standalone phase")
        phases = [current]
    else:
        _, phases = milestone.milestone_records(records, slug)
    item: JsonObject = {
        "kind": "phase" if phase else "milestone",
        "slug": slug,
        "status": "pending",
        "crashes": 0,
    }
    for current in phases:
        if not phase and current.record["lifecycle_state"] == "done":
            continue
        if problems := outline_problems(current.subject, records):
            raise ValueError(f"{current.subject}: {'; '.join(problems)}")
        place = phase_place(current, repo)
        if phase and is_milestone_branch(place.base.removeprefix("refs/heads/")):
            raise ValueError(f"{slug!r} targets a milestone branch")
    with edit(directory(repo)) as entries:
        if any(key(entry) == key(item) for entry in entries):
            raise ValueError(f"{slug!r} is already queued as {item['kind']}")
        slot = len(entries) + 1 if position is None else position
        if not 1 <= slot <= len(entries) + 1:
            raise ValueError(f"--position must be between 1 and {len(entries) + 1}")
        entries.insert(slot - 1, item)
    return item


def remove(
    repo: Path,
    slug: str | None = None,
    *,
    phase: bool = False,
    finished: bool = False,
) -> int:
    if finished and (slug is not None or phase):
        raise ValueError("--finished cannot be combined with a slug or --phase")
    if not finished and slug is None:
        raise ValueError("provide a slug or --finished")
    with edit(directory(repo)) as entries:
        if finished:
            previous = len(entries)
            entries[:] = [entry for entry in entries if entry["status"] not in ("done", "stopped")]
            return previous - len(entries)
        for index, item in enumerate(entries):
            if key(item) == ("phase" if phase else "milestone", slug):
                if item["status"] == "running":
                    raise ValueError(f"{slug!r} is running")
                del entries[index]
                return 1
        raise ValueError(f"{slug!r} is not queued")

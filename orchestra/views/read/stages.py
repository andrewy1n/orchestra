from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import orchestra.views.read.store as store
from orchestra.canon.errors import StoreError
from orchestra.canon.lifecycle import LIVE_STAGED_STATES
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.landing.landing import LandingPlaceError, phase_place
from orchestra.conductor.phases.progress.phase_progress import (
    STAGES,
    PhaseProgress,
    PhasePullRequest,
    StageState,
    assess,
    blueprint_phase_requirements,
    phase_facts,
    unavailable_progress,
    with_gate_missing,
)
from orchestra.score.lookups import current_phases, prepare_records
from orchestra.score.planning.blueprint import current_blueprint_record
from orchestra.score.planning.phase import read_phase
from orchestra.tools import ToolError
from orchestra.views.read.landing import RefReader, read_refs
from orchestra.views.read.pull_requests import (
    PullRequestListing,
    listing_version,
    phase_pull_request,
)

_cache_lock = threading.Lock()
_cache: dict[str, tuple[str, dict[str, PhaseProgress]]] = {}
_READ_ERRORS = (StoreError, ToolError, OSError, ValueError)


def finished_progress() -> PhaseProgress:
    return PhaseProgress(tuple(StageState(stage, "done") for stage in STAGES), None, "", ())


def _assessed(
    target: Project,
    records: Sequence[Record],
    record: Record,
    pull_request: PhasePullRequest | None,
) -> PhaseProgress:
    done = record["lifecycle_state"] == "done"
    if done and current_blueprint_record(records, record["subject"]) is None:
        return finished_progress()
    phase = read_phase(record)
    if done:
        progress = finished_progress()
    else:
        try:
            facts = phase_facts(
                target,
                records,
                phase,
                pull_request=pull_request.state if pull_request else None,
            )
            progress = with_gate_missing(target, records, facts, assess(facts))
        except LandingPlaceError as exc:
            progress = unavailable_progress(str(exc))
    requirements = blueprint_phase_requirements(target, records, phase)
    return replace(progress, requirements=tuple(requirements.values()))


def assess_phases(
    target: Project,
    records: Sequence[Record],
    pull_requests: PullRequestListing = (),
) -> dict[str, PhaseProgress]:
    found: dict[str, PhaseProgress] = {}
    with prepare_records(records):
        for subject, record in current_phases(records).items():
            if record["lifecycle_state"] in LIVE_STAGED_STATES:
                pull_request = None
                try:
                    pull_request = phase_pull_request(
                        records, record, target.project_root, pull_requests
                    )
                    progress = _assessed(target, records, record, pull_request)
                except _READ_ERRORS as exc:
                    progress = unavailable_progress(f"progress unavailable: {exc}")
                found[subject] = replace(progress, pull_request=pull_request)
    return found


def refs_fingerprint(
    target: Project,
    records: Sequence[Record],
    read_ref: RefReader | None = None,
    strict: bool = False,
) -> str:
    refs: set[tuple[Path, str]] = set()
    for record in current_phases(records).values():
        if record["lifecycle_state"] not in LIVE_STAGED_STATES:
            continue
        try:
            phase = read_phase(record)
            place = phase_place(phase, target.project_root)
        # nosemgrep: orchestra.fail-loud-except -- a phase with no landing section has no refs to watch
        except LandingPlaceError:
            continue
        # nosemgrep: orchestra.fail-loud-except -- the cache token skips it; the read itself reports the error
        except _READ_ERRORS:
            continue
        refs.add((place.repo, f"refs/heads/{place.branch}"))
        refs.add((place.repo, place.base))
    by_repo: dict[Path, set[str]] = {}
    for repo, ref in refs:
        by_repo.setdefault(repo, set()).add(ref)
    lines: list[str] = []
    for repo in sorted(by_repo):
        if read_ref is None:
            found = read_refs(repo, by_repo[repo], strict=strict)
        else:
            found = {ref: read_ref(repo, ref) for ref in by_repo[repo]}
        lines.extend(
            f"{repo}\0{ref}\0{(found[ref] or '').strip() or 'missing'}"
            for ref in sorted(by_repo[repo])
        )
    return "\n".join(lines)


def load_phase_progress(
    target: Project,
    token: str,
    read_ref: RefReader | None = None,
    pull_requests: PullRequestListing = (),
    strict_refs: bool = False,
) -> dict[str, PhaseProgress]:
    catalog = store.catalog_at_token(target, token)
    with store.pinned(catalog):
        records = catalog.records
        key = str(target.store_path)
        version = "\n".join(
            (
                token,
                listing_version(pull_requests),
                refs_fingerprint(target, records, read_ref, strict_refs),
            )
        )
        with _cache_lock:
            cached = _cache.get(key)
            if cached is not None and cached[0] == version:
                return cached[1]
            found = assess_phases(target, records, pull_requests)
            _cache[key] = (version, found)
            return found

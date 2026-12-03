from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from orchestra.canon.payload_view import payload_field_equals, payload_list_contains
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.score.lookups import current_phase, record_order, records_of_type
from orchestra.score.planning.effort import current_effort

Step = Literal["spec", "design", "tasks", "execute", "verify", "land"]
Authority = Literal["user-approval", "explicit-delegation"]
REVIEW_AUTHORITIES: tuple[Authority, ...] = ("user-approval", "explicit-delegation")
ReadinessStatus = Literal["ready", "missing", "blocked", "stale"]

_CONTRACT_SECTIONS = ("Problem", "Requirements", "Non-goals", "Invariants", "Assumptions")
_APPROACH_SECTIONS = ("Approach", "Architecture", "Interfaces", "Decisions", "Tradeoffs", "Risks")
_PROOF_SECTIONS = ("Exit criteria", "Proof", "Verification", "Acceptance criteria")


@dataclass(frozen=True)
class LightPhaseFingerprints:
    contract: str
    approach: str
    proof: str


@dataclass(frozen=True)
class StepReadiness:
    step: Step
    status: ReadinessStatus
    review: Record | None
    reason: str | None = None


@dataclass(frozen=True)
class ProtectedPathsApproval:
    state: Literal["current", "missing", "stale"]
    reason: str


class WorkflowReviewError(ValueError):
    pass


def deliver_run_for_task_plan(records: Sequence[Record], phase: str, effort: str) -> Record | None:
    return max(
        (
            run
            for run in records_of_type(records, "score:run")
            if run["lifecycle_state"] == "active"
            and payload_field_equals(run, "operation", "deliver")
            and payload_field_equals(run, "effort", effort)
            and payload_list_contains(run, "phases", phase)
        ),
        key=record_order,
        default=None,
    )


def task_plan_preauthorized(records: Sequence[Record], phase: str, effort: str) -> bool:
    goal = current_effort(records, effort)
    return (goal is not None and goal.autonomy in ("auto-plan", "auto-phases")) or (
        deliver_run_for_task_plan(records, phase, effort) is not None
    )


def step_review_operation(
    phase: str,
    effort: str,
    step: Step,
    artifact: Record,
    sources: Sequence[Record],
    fingerprint: str,
    authority: Authority,
    basis: str,
) -> JsonObject:
    return {
        "op": "create",
        "type": "score:step-review",
        "subject": f"{phase}-{step}-{fingerprint[:16]}",
        "payload": {
            "effort": effort,
            "phase": phase,
            "step": step,
            "reviewed_artifact": artifact["id"],
            "reviewed_revision": artifact["revision"],
            "input_fingerprint": fingerprint,
            "source_reviews": [record["id"] for record in sources],
            "authority": authority,
            "basis": basis,
        },
    }


def _fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _sections(body: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in body.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            sections.setdefault(current, [])
        elif current is not None:
            sections[current].append(line.rstrip())
    return sections


def _section_fingerprint(sections: dict[str, list[str]], names: tuple[str, ...]) -> str:
    content = "\n".join(
        f"## {name}\n" + "\n".join(sections[name]).strip() for name in names if name in sections
    )
    return _fingerprint(content)


def light_phase_fingerprints(body: str) -> LightPhaseFingerprints:
    sections = _sections(body)
    return LightPhaseFingerprints(
        contract=_section_fingerprint(sections, _CONTRACT_SECTIONS),
        approach=_section_fingerprint(sections, _APPROACH_SECTIONS),
        proof=_section_fingerprint(sections, _PROOF_SECTIONS),
    )


def _phase_record(records: Sequence[Record], phase: str) -> Record | None:
    return current_phase(phase, records)


def _latest_step_review(records: Sequence[Record], phase: str, step: Step) -> Record | None:
    candidates = [
        record
        for record in records_of_type(records, "score:step-review")
        if record["payload"].get("phase") == phase and record["payload"].get("step") == step
    ]
    artifact = artifact_for_step(records, phase, step)
    dependencies: tuple[Step, ...]
    if step == "design":
        dependencies = ("spec",)
    elif step == "tasks":
        dependencies = ("spec", "design")
    else:
        dependencies = ()
    sources = [_latest_step_review(records, phase, dependency) for dependency in dependencies]
    if artifact is not None and all(source is not None for source in sources):
        current_sources = [source for source in sources if source is not None]
        source_ids = [source["id"] for source in current_sources]
        fingerprint = step_input_fingerprint(step, artifact, current_sources, records, phase=phase)
        current = [
            record
            for record in candidates
            if record["payload"].get("reviewed_artifact") == artifact["id"]
            and record["payload"].get("source_reviews") == source_ids
            and record["payload"].get("input_fingerprint") == fingerprint
        ]
        if current:
            return max(current, key=record_order)
    return max(candidates, key=record_order) if candidates else None


def _active_artifact(records: Sequence[Record], phase: str, record_type: str) -> Record | None:
    candidates = [
        record
        for record in records_of_type(records, record_type)
        if record["payload"].get("phase") == phase and record["lifecycle_state"] == "active"
    ]
    return max(candidates, key=record_order) if candidates else None


def artifact_for_step(records: Sequence[Record], phase: str, step: Step) -> Record | None:
    phase_record = _phase_record(records, phase)
    if phase_record is None:
        return None
    light = phase_record["payload"].get("weight") == "light"
    if light:
        return phase_record
    if step == "spec":
        return _active_artifact(records, phase, "score:specification")
    if step == "design":
        return _active_artifact(records, phase, "score:design")
    if step in ("tasks", "execute", "verify", "land"):
        return phase_record
    return None


def _behavior_question(record: Record, phase: str) -> bool:
    payload = record["payload"]
    if (
        record["record_type"] != "score:continuity-question"
        or record["lifecycle_state"] not in ("open", "deferred")
        or payload.get("phase") != phase
        or payload.get("blocking") is not True
    ):
        return False
    scope = payload.get("scope")
    if isinstance(scope, str) and scope.startswith("task:"):
        return False
    question = payload.get("question")
    text = " ".join(item for item in (scope, question) if isinstance(item, str)).lower()
    return any(term in text for term in ("spec", "behavior", "behaviour"))


def has_blocking_behavior_question(records: Sequence[Record], phase: str) -> bool:
    return any(
        _behavior_question(record, phase)
        for record in records_of_type(records, "score:continuity-question")
    )


def _source_reviews(records: Sequence[Record], phase: str, step: Step) -> list[Record]:
    dependencies: tuple[Step, ...]
    if step == "design":
        dependencies = ("spec",)
    elif step == "tasks":
        dependencies = ("spec", "design")
    else:
        dependencies = ()
    reviews = [_latest_step_review(records, phase, dependency) for dependency in dependencies]
    return [review for review in reviews if review is not None]


def _light_step_fingerprint(step: Step, artifact: Record) -> str:
    fingerprints = light_phase_fingerprints(artifact.get("body", ""))
    if step == "spec":
        parts = (fingerprints.contract,)
    elif step == "design":
        parts = (fingerprints.contract, fingerprints.approach)
    elif step == "tasks":
        parts = (fingerprints.contract, fingerprints.approach, fingerprints.proof)
    else:
        parts = (fingerprints.contract, fingerprints.approach, fingerprints.proof)
    return _fingerprint("\0".join(parts))


def _task_plan_fingerprint(phase: str, records: Sequence[Record]) -> str:
    work_items: list[dict[str, JsonValue]] = []
    for record in records_of_type(records, "score:work-item"):
        if record["payload"].get("phase") != phase or record["lifecycle_state"] == "superseded":
            continue
        payload = record["payload"]
        item: dict[str, JsonValue] = {"subject": record["subject"]}
        for key in (
            "title",
            "kind",
            "executor",
            "requirements",
            "decisions",
            "depends_on",
            "size",
            "estimate_minutes",
        ):
            if key in payload:
                item[key] = payload[key]
        item["body"] = record.get("body", "")
        work_items.append(item)
    acceptances: list[dict[str, JsonValue]] = []
    for record in records_of_type(records, "score:acceptance"):
        if record["payload"].get("phase") != phase or record["lifecycle_state"] != "active":
            continue
        payload = record["payload"]
        item = {"subject": record["subject"]}
        for key in ("requirement", "requirements", "method", "verify_command"):
            if key in payload:
                item[key] = payload[key]
        acceptances.append(item)

    def subject_key(item: dict[str, JsonValue]) -> str:
        subject = item.get("subject")
        return subject if isinstance(subject, str) else ""

    return _fingerprint(
        json.dumps(
            {
                "work_items": sorted(work_items, key=subject_key),
                "acceptances": sorted(acceptances, key=subject_key),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def _protected_paths_fingerprint(
    artifact: Record, records: Sequence[Record], phase: str
) -> str | None:
    if artifact["record_type"] == "score:phase":
        phase_record: Record | None = artifact
    else:
        phase_record = current_phase(phase, records)
    if phase_record is None:
        return None
    sections = _sections(phase_record.get("body", ""))
    if "Protected paths" not in sections:
        return None
    return _section_fingerprint(sections, ("Protected paths",))


def step_input_fingerprint(
    step: Step,
    artifact: Record,
    source_reviews: Sequence[Record],
    records: Sequence[Record],
    *,
    phase: str,
) -> str:
    if artifact["record_type"] == "score:phase" and artifact["payload"].get("weight") == "light":
        artifact_fingerprint = _light_step_fingerprint(step, artifact)
        if step == "tasks":
            artifact_fingerprint = _fingerprint(
                artifact_fingerprint + _task_plan_fingerprint(artifact["subject"], records)
            )
    elif step == "tasks" and artifact["record_type"] == "score:phase":
        artifact_fingerprint = _task_plan_fingerprint(artifact["subject"], records)
    else:
        artifact_fingerprint = f"{artifact['id']}:{artifact['revision']}"
    if step == "design":
        protected = _protected_paths_fingerprint(artifact, records, phase)
        if protected is not None:
            artifact_fingerprint = _fingerprint(artifact_fingerprint + protected)
    sources = [f"{review['id']}:{review['revision']}" for review in source_reviews]
    return _fingerprint(json.dumps([step, artifact_fingerprint, sources], separators=(",", ":")))


def _review_sources(review: Record) -> list[str]:
    values = review["payload"].get("source_reviews", [])
    if not isinstance(values, list):
        return []
    return [value for value in values if isinstance(value, str)]


def step_readiness(records: Sequence[Record], phase: str, step: Step) -> StepReadiness:
    if step == "spec" and has_blocking_behavior_question(records, phase):
        return StepReadiness(
            step, "blocked", _latest_step_review(records, phase, step), "blocking behavior question"
        )
    artifact = artifact_for_step(records, phase, step)
    if artifact is None:
        return StepReadiness(step, "missing", None, "reviewed output is missing")
    review = _latest_step_review(records, phase, step)
    if review is None:
        return StepReadiness(step, "missing", None, "approval review is missing")
    upstream_steps: tuple[Step, ...]
    if step == "design":
        upstream_steps = ("spec",)
    elif step == "tasks":
        upstream_steps = ("spec", "design")
    else:
        upstream_steps = ()
    for upstream_step in upstream_steps:
        upstream = step_readiness(records, phase, upstream_step)
        if upstream.status != "ready":
            return StepReadiness(
                step, "stale", review, f"{upstream_step} review is {upstream.status}"
            )
    sources = _source_reviews(records, phase, step)
    if len(sources) != len(upstream_steps):
        return StepReadiness(step, "missing", review, "upstream review is missing")
    source_ids = [record["id"] for record in sources]
    if review["payload"].get("reviewed_artifact") != artifact["id"]:
        return StepReadiness(step, "stale", review, "reviewed artifact changed")
    if (
        artifact["record_type"] != "score:phase"
        and review["payload"].get("reviewed_revision") != artifact["revision"]
    ):
        return StepReadiness(step, "stale", review, "reviewed revision changed")
    if _review_sources(review) != source_ids:
        return StepReadiness(step, "stale", review, "source reviews changed")
    if review["payload"].get("input_fingerprint") != step_input_fingerprint(
        step, artifact, sources, records, phase=phase
    ):
        return StepReadiness(step, "stale", review, "reviewed inputs changed")
    if review["payload"].get("authority") not in REVIEW_AUTHORITIES:
        return StepReadiness(step, "missing", review, "review lacks required authority")
    return StepReadiness(step, "ready", review)


def protected_paths_approval(records: Sequence[Record], phase: str) -> ProtectedPathsApproval:
    readiness = step_readiness(records, phase, "design")
    reason = readiness.reason or f"design review is {readiness.status}"
    if readiness.status == "ready":
        return ProtectedPathsApproval("current", "design review covers the protected paths")
    if readiness.status == "stale":
        return ProtectedPathsApproval("stale", reason)
    return ProtectedPathsApproval("missing", reason)

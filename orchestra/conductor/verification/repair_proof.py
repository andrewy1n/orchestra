"""The regression proof and the sign-off of a linked repair, read and written as check-runs.

A proof has the subject `<phase>:repair-<slug>`, the trigger `phase-verify` and the method
`check`. A sign-off has the same subject, the method `manual` and a signer. The gate, the merge
decision, the stage of a repair and `close` all read them through this module.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.check_run import CHECK_RUN_TYPE, CheckRun, read_check_runs
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.verification.evidence.revision import revision_matches
from orchestra.score.lookups import corrected_ids
from orchestra.score.planning.phase import Phase
from orchestra.score.planning.repair import Repair, linked_repairs
from orchestra.score.workflow.workflow_blockers import is_signed
from orchestra.tools import Git
from orchestra.tuner.meta.regression_replay import RegressionReplay, RunResult, replay_regression

PROOF_TRIGGER = "phase-verify"
PROOF_SIGNER = "repair proof"
PROOF_METHOD = "regression"
SIGN_OFF_TERM = "repair-sign-off"
PROOF_TERM = "repair-proof"

Covers = Callable[[str], bool]


def proof_subject(phase: str, slug: str) -> str:
    return f"{phase}:repair-{slug}"


def regression_repairs(repairs: Sequence[Repair]) -> tuple[Repair, ...]:
    return tuple(repair for repair in repairs if repair.proof == PROOF_METHOD)


def sign_off_repairs(repairs: Sequence[Repair]) -> tuple[Repair, ...]:
    return tuple(repair for repair in repairs if repair.proof != PROOF_METHOD)


def start_problems(repairs: Sequence[Repair], runner_problem: str | None) -> list[str]:
    """What stops a phase from proving each open linked repair, one line per repair."""
    problems: list[str] = []
    for repair in repairs:
        if repair.resolution is not None:
            continue
        missing: list[str] = []
        approved = repair.exception is not None and repair.exception_approved_by is not None
        if repair.repro is None and not approved:
            missing.append("a repro or an approved exception")
        if repair.proof == PROOF_METHOD:
            if repair.regression_test is None:
                missing.append("a regression_test")
            if runner_problem is not None:
                missing.append(runner_problem)
        if missing:
            problems.append(f"repair {repair.subject} needs {' and '.join(missing)}")
    return problems


def runner_problem(runner: Sequence[str]) -> str | None:
    """Why `runner` cannot prove a regression, or None when it is a pytest runner with a report."""
    if runner.count("{tests}") != 1:
        return "a runner that takes one {tests} argument"
    if not any("{report}" in item for item in runner):
        return "a runner that writes a JUnit report to {report}"
    if not any("pytest" in item for item in runner):
        return "a pytest runner"
    return None


@dataclass(frozen=True)
class ProofRun:
    run: CheckRun
    repair: str
    test_id: str
    base_commit: str
    head: str
    reason: str | None
    detail: str
    base_outcome: str
    head_outcome: str
    base_output: str
    head_output: str

    @property
    def passed(self) -> bool:
        return self.run.result == "pass"

    @property
    def write_key(self) -> tuple[str, int]:
        return (self.run.recorded_at, self.run.write_order)


def _indent(text: str) -> str:
    return "\n".join(f"    {line}" if line else "" for line in text.splitlines())


def _side(title: str, commit: str, result: RunResult) -> str:
    return (
        f"## {title}\n\ncommit: {commit}\noutcome: {result.outcome}\n\n{_indent(result.output)}\n"
    )


def render_proof(replay: RegressionReplay, repair: str) -> str:
    verdict = "proved" if replay.reason is None else replay.reason
    return (
        f"## Repair\n\n{repair}\n\n## Test\n\n{replay.test_id}\n\n"
        f"## Result\n\n{verdict}: {replay.detail()}\n\n"
        f"{_side('Base', replay.base_commit, replay.base)}\n"
        f"{_side('Head', replay.head, replay.on_head)}"
    )


_SECTION = re.compile(r"^## (\w+)$")


def _sections(body: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in body.splitlines():
        found = _SECTION.match(line)
        if found:
            current = sections.setdefault(found.group(1), [])
        elif current is not None:
            current.append(line)
    return sections


def _field(lines: list[str], name: str) -> str:
    prefix = f"{name}: "
    for line in lines:
        if line.startswith(prefix):
            return line.removeprefix(prefix).strip()
    return ""


def _output(lines: list[str]) -> str:
    text = [
        line.removeprefix("    ") for line in lines if not line.startswith(("commit:", "outcome:"))
    ]
    return "\n".join(text).strip("\n")


def read_proof(run: CheckRun) -> ProofRun:
    """Read a proof check-run; a body that does not read names the record."""
    record = run.record
    if run.repair is None or run.runner is None or run.replay_revision is None:
        raise RecordShapeError(record["id"], "repair", "a proof needs repair, runner and base")
    sections = _sections(record.get("body") or "")
    result = "\n".join(sections.get("Result", [])).strip()
    base, head = sections.get("Base"), sections.get("Head")
    if not result or base is None or head is None:
        raise RecordShapeError(record["id"], "body", "a proof body needs Result, Base and Head")
    reason, _, detail = result.partition(": ")
    return ProofRun(
        run=run,
        repair=run.repair,
        test_id=run.runner,
        base_commit=run.replay_revision,
        head=run.revision,
        reason=None if reason == "proved" else reason,
        detail=detail,
        base_outcome=_field(base, "outcome"),
        head_outcome=_field(head, "outcome"),
        base_output=_output(base),
        head_output=_output(head),
    )


def _live_runs(records: Sequence[Record], phase: str, slug: str | None) -> list[CheckRun]:
    runs = [
        run
        for run in read_check_runs(records)
        if run.repair is not None
        and (slug is None or run.repair == slug)
        and run.phase == phase
        and run.trigger == PROOF_TRIGGER
    ]
    if not runs:
        return []
    corrected = corrected_ids(records, snapshot=False)
    return [run for run in runs if run.id not in corrected]


def proof_runs(records: Sequence[Record], phase: str, slug: str | None = None) -> list[ProofRun]:
    """The proofs of the phase in write order. A sign-off is not a proof."""
    found = [read_proof(run) for run in _live_runs(records, phase, slug) if run.method == "check"]
    return sorted(found, key=lambda proof: proof.write_key)


def sign_offs(records: Sequence[Record], phase: str, slug: str) -> list[CheckRun]:
    """The valid sign-offs of a repair in write order; an unsigned or failing one is ignored."""
    found = [
        run
        for run in _live_runs(records, phase, slug)
        if run.method == "manual" and run.result == "pass" and is_signed(run)
    ]
    return sorted(found, key=lambda run: (run.recorded_at, run.write_order))


def latest_proof(records: Sequence[Record], phase: str, slug: str) -> ProofRun | None:
    found = proof_runs(records, phase, slug)
    return found[-1] if found else None


def failed_proof_note(proof: ProofRun | None) -> str | None:
    """The reason of the latest proof when it failed, for display beside a stage."""
    if proof is None or proof.passed:
        return None
    return f"{proof.reason or 'failed'}: {proof.detail}"


@dataclass(frozen=True)
class ProofStatus:
    holds: bool
    detail: str


def proof_status(repair: Repair, proofs: Sequence[ProofRun], covers: Covers) -> ProofStatus:
    """Whether a passing proof of the current test covers the head, for one regression repair."""
    name = repair.subject
    test = repair.regression_test
    if test is None:
        return ProofStatus(False, f"repair {name} has no regression_test")
    mine = [proof for proof in proofs if proof.repair == name]
    if not mine:
        return ProofStatus(False, f"no regression proof of repair {name}")
    current = [proof for proof in mine if proof.test_id == test]
    if not current:
        return ProofStatus(
            False, f"the proofs of repair {name} name {mine[-1].test_id}, not the test {test}"
        )
    here = [proof for proof in current if covers(proof.head)]
    if not here:
        return ProofStatus(
            False, f"no proof of repair {name} covers the head; the latest is at {current[-1].head}"
        )
    latest = here[-1]
    if not latest.passed:
        return ProofStatus(
            False, f"the regression proof of repair {name} failed: {_reason_text(latest)}"
        )
    return ProofStatus(True, "")


def _reason_text(proof: ProofRun) -> str:
    return f"{proof.reason or 'failed'}: {proof.detail}"


def sign_off_status(repair: Repair, signed: Sequence[CheckRun], covers: Covers) -> ProofStatus:
    """Whether a sign-off covers the head, for one repair with another proof method."""
    if any(covers(run.revision) for run in signed):
        return ProofStatus(True, "")
    return ProofStatus(
        False,
        f"repair {repair.subject} needs a sign-off ({repair.proof} proof); "
        f"run `orchestra repair sign-off {repair.subject}`",
    )


def record_proof(
    project: Project,
    *,
    phase: str,
    effort: str,
    repair: str,
    replay: RegressionReplay,
    duration_s: float,
) -> Record:
    subject = proof_subject(phase, repair)
    payload: JsonObject = {
        "repair": repair,
        "criterion_id": subject,
        "revision": replay.head,
        "effort": effort,
        "phase": phase,
        "method": "check",
        "signed_by": PROOF_SIGNER,
        "result": "pass" if replay.proved else "fail",
        "trigger": PROOF_TRIGGER,
        "runner": replay.test_id,
        "replay_revision": replay.base_commit,
        "timed_out": replay.timed_out,
        "duration_s": round(duration_s, 3),
    }
    return project.create(
        record_type=CHECK_RUN_TYPE,
        subject=subject,
        payload=payload,
        body=render_proof(replay, repair),
    )


def reusable_proof(
    proofs: Sequence[ProofRun], repair: Repair, head: str, base_commit: str
) -> ProofRun | None:
    """The latest proof at `head` that names the current test and base commit."""
    for proof in reversed(proofs):
        if (
            proof.repair == repair.subject
            and proof.test_id == repair.regression_test
            and proof.base_commit == base_commit
            and revision_matches(proof.head, head)
        ):
            return proof
    return None


def proof_summary(proof: ProofRun) -> str:
    """What a fix job needs: the repair, the test, both outcomes and both outputs."""
    return (
        f"Repair {proof.repair}: the regression proof failed ({_reason_text(proof)}).\n"
        f"Test: {proof.test_id}\n"
        f"Base {proof.base_commit}: {proof.base_outcome}\n"
        f"Head {proof.head}: {proof.head_outcome}"
    )


@dataclass(frozen=True)
class Proved:
    repair: str
    passed: bool
    reason: str | None
    reused: bool


def prove_repairs(
    project: Project,
    phase: Phase,
    worktree: Path,
    base: str,
    head: str,
    runner: Sequence[str],
    *,
    only: str | None = None,
) -> tuple[Proved, ...]:
    """Prove each open linked repair that a regression test covers, and record each new proof.

    A recorded proof at `head` that names the current test and base commit is not run again.
    """
    repairs = [
        repair
        for repair in regression_repairs(linked_repairs(phase.repairs, project.records()))
        if repair.resolution is None and (only is None or repair.subject == only)
    ]
    if only is not None and not repairs:
        raise ValueError(f"phase {phase.subject!r} has no open regression repair {only!r}")
    base_commit = Git(worktree).merge_base(base, head)
    proved: list[Proved] = []
    for repair in repairs:
        test = repair.regression_test
        if test is None:
            raise ValueError(f"repair {repair.subject} has no regression_test")
        proofs = proof_runs(project.records(), phase.subject, repair.subject)
        found = reusable_proof(proofs, repair, head, base_commit)
        if found is not None:
            proved.append(Proved(repair.subject, found.passed, found.reason, True))
            continue
        started = time.monotonic()
        replay = replay_regression(worktree, base, head, test, runner)
        record_proof(
            project,
            phase=phase.subject,
            effort=phase.effort,
            repair=repair.subject,
            replay=replay,
            duration_s=time.monotonic() - started,
        )
        proved.append(Proved(repair.subject, replay.proved, replay.reason, False))
    return tuple(proved)

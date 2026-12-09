"""Decide whether a landed task may close to done."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict, TypeGuard

from orchestra.canon.check_run import CheckRun, read_check_run, read_check_runs
from orchestra.canon.errors import StoreError
from orchestra.canon.project import Project, StoreBindingError
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.conductor.model_types import planning_payload
from orchestra.conductor.tasks import land_task, wave
from orchestra.conductor.tasks.task_checks import run_task_checks
from orchestra.score.lookups import current_phase, latest_record, record_order
from orchestra.score.planning.acceptance import Acceptance, read_acceptance
from orchestra.score.planning.blueprint import current_blueprint
from orchestra.score.planning.oracle_policy import (
    OraclePolicy,
    parse_freeze,
    parse_hashes,
    resolve_oracle_policy,
)
from orchestra.tools import Git, ToolError

if TYPE_CHECKING:
    from orchestra.conductor.tasks.verification_run import VerificationRun

CODE_DONE = 0
CODE_FAILED = 1
CODE_PENDING_HUMAN = 3
MANUAL_EXIT = 3
RUNNER_METHODS = frozenset({"tdd", "check"})
RUNNER_MARKER = "orchestra"


class CloseRefused(Exception):
    """Policy refusal -- exit 2, distinct from a malformed request."""

    def __init__(self, *args: object, check_run_ops: list[JsonObject] | None = None) -> None:
        super().__init__(*args)
        self.check_run_ops: list[JsonObject] = check_run_ops or []


class OracleAdapterUnavailable(Exception):
    """Oracle-backed close needs the tuner library.

    An installed Orchestra CLI serves every other subcommand without tuner
    importable; this gate refuses clearly when the import fails.
    """


class CriterionRequest(TypedDict):
    criterion_id: str
    method: str | None
    result: str
    revision: str
    signed_by: str
    check_run_id: str
    red_check_run_id: str
    red_result: str
    red_runner: str
    red_revision: str
    red_diff_sha256: str
    red_body: str
    red_failing_node_ids: str
    runner: str
    _provided_fields: list[str]


@dataclass(frozen=True)
class CloseRefusal:
    reason: str


@dataclass(frozen=True)
class CloseApproval:
    pass


CloseDecision = CloseRefusal | CloseApproval


def entry_has(entry: CriterionRequest, key: str) -> bool:
    return key in entry["_provided_fields"]


def _entry_passed(entry: CriterionRequest) -> bool:
    return entry.get("result") == "pass"


def _is_git_ancestor(ancestor: str, descendant: str, cwd: Path) -> bool:
    """True when ancestor == descendant or ancestor is a git ancestor of descendant."""
    if ancestor == descendant:
        return True
    try:
        return Git(cwd).is_ancestor(ancestor, descendant)
    except ToolError as error:
        detail = error.stderr.strip() or str(error)
        raise CloseRefused(
            f"cannot check git ancestry of {ancestor} and {descendant}: {detail}"
        ) from error


def _sha256_digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def hash_file_at_revision(cwd: Path, revision: str, relpath: str) -> str:
    """Content hash of ``relpath`` at a store-backed check-run revision."""
    content = Git(cwd).show_bytes(revision, relpath)
    if content is None:
        raise FileNotFoundError(relpath)
    return _sha256_digest(content)


def tree_oracle_hashes(
    cwd: Path,
    revision: str,
    frozen: dict[str, str],
) -> dict[str, str]:
    """Hash each frozen oracle path at ``revision`` in ``cwd``."""
    out: dict[str, str] = {}
    for relpath in frozen:
        out[relpath] = hash_file_at_revision(cwd, revision, relpath)
    return out


def _load_check_run(
    check_run_id: str,
    *,
    criterion_id: JsonValue,
    label: str,
    project: Project,
) -> Record:
    try:
        return project.get(check_run_id, "tuner:check-run")
    except StoreError as exc:
        raise CloseRefused(
            f"criterion {criterion_id!r}: {label} check_run_id "
            f"{check_run_id!r} not found in artifact store"
        ) from exc


def _match_field(
    *,
    criterion_id: JsonValue,
    label: str,
    field: str,
    requested: JsonValue,
    stored: JsonValue,
) -> None:
    if requested != stored:
        raise CloseRefused(
            f"criterion {criterion_id!r}: {label} {field} mismatch "
            f"(request={requested!r}, store={stored!r})"
        )


def _resolve_green_check_run(
    entry: CriterionRequest,
    *,
    project: Project,
) -> CheckRun:
    """Load and match the green/primary check-run."""
    criterion_id = entry.get("criterion_id")
    check_run_id = entry["check_run_id"]
    record = _load_check_run(
        check_run_id,
        criterion_id=criterion_id,
        label="check_run_id",
        project=project,
    )
    run = read_check_run(record)

    _match_field(
        criterion_id=criterion_id,
        label="check-run",
        field="criterion_id",
        requested=criterion_id,
        stored=run.criterion_id,
    )
    _match_field(
        criterion_id=criterion_id,
        label="check-run",
        field="result",
        requested=entry.get("result"),
        stored=run.result,
    )

    stored_runner = run.runner
    if stored_runner != RUNNER_MARKER:
        raise CloseRefused(
            f"criterion {criterion_id!r}: check-run is not runner-produced "
            f"(runner must be {RUNNER_MARKER!r}, got {stored_runner!r})"
        )
    if entry_has(entry, "runner"):
        _match_field(
            criterion_id=criterion_id,
            label="check-run",
            field="runner",
            requested=entry.get("runner"),
            stored=stored_runner,
        )

    if entry_has(entry, "revision"):
        _match_field(
            criterion_id=criterion_id,
            label="check-run",
            field="revision",
            requested=entry.get("revision"),
            stored=run.revision,
        )

    return run


def _resolve_red_check_run(
    entry: CriterionRequest,
    *,
    project: Project,
) -> CheckRun:
    """Load and match the red check-run."""
    criterion_id = entry.get("criterion_id")
    red_id = entry.get("red_check_run_id")
    if not red_id:
        raise CloseRefused(
            f"criterion {criterion_id!r}: tdd done close requires "
            "red_check_run_id (runner-produced fail preceding the green)"
        )

    record = _load_check_run(
        red_id,
        criterion_id=criterion_id,
        label="red_check_run_id",
        project=project,
    )
    run = read_check_run(record)

    _match_field(
        criterion_id=criterion_id,
        label="red check-run",
        field="criterion_id",
        requested=criterion_id,
        stored=run.criterion_id,
    )

    if entry_has(entry, "red_result"):
        _match_field(
            criterion_id=criterion_id,
            label="red check-run",
            field="result",
            requested=entry.get("red_result"),
            stored=run.result,
        )
    if entry_has(entry, "red_runner"):
        _match_field(
            criterion_id=criterion_id,
            label="red check-run",
            field="runner",
            requested=entry.get("red_runner"),
            stored=run.runner,
        )
    if entry_has(entry, "red_revision"):
        _match_field(
            criterion_id=criterion_id,
            label="red check-run",
            field="revision",
            requested=entry.get("red_revision"),
            stored=run.revision,
        )
    if entry_has(entry, "red_diff_sha256"):
        _match_field(
            criterion_id=criterion_id,
            label="red check-run",
            field="diff_sha256",
            requested=entry.get("red_diff_sha256"),
            stored=run.diff_sha256,
        )

    return run


def _enforce_red_first_from_store(
    entry: CriterionRequest,
    *,
    green: CheckRun,
    red: CheckRun,
    cwd: Path,
) -> None:
    """Refuse tdd done closes whose store red does not precede store green."""
    criterion_id = entry.get("criterion_id")

    red_result = red.result
    if red_result != "fail":
        raise CloseRefused(
            f"criterion {criterion_id!r}: red evidence result must be 'fail', got {red_result!r}"
        )

    red_runner = red.runner
    if red_runner != RUNNER_MARKER:
        raise CloseRefused(
            f"criterion {criterion_id!r}: red check-run is not runner-produced "
            f"(runner must be {RUNNER_MARKER!r}, got {red_runner!r})"
        )

    red_revision = red.revision
    if not red_revision:
        raise CloseRefused(f"criterion {criterion_id!r}: red evidence missing revision")

    if red_revision == "dirty":
        digest = red.diff_sha256 or ""
        if not digest:
            raise CloseRefused(
                f"criterion {criterion_id!r}: dirty red requires non-empty diff_sha256"
            )
        return

    # SHA red: request must still carry green revision (anti-gap), and it
    # must match the store; ancestry uses the store revision.
    if not entry_has(entry, "revision"):
        raise CloseRefused(
            f"criterion {criterion_id!r}: green revision required for git-ancestry red-first check"
        )
    green_revision = green.revision
    if not green_revision:
        raise CloseRefused(
            f"criterion {criterion_id!r}: green revision required for git-ancestry red-first check"
        )
    if green_revision == "dirty":
        raise CloseRefused(
            f"criterion {criterion_id!r}: cannot verify red-first ordering "
            "when green revision is dirty and red is a SHA"
        )

    if not _is_git_ancestor(red_revision, green_revision, cwd):
        raise CloseRefused(
            f"criterion {criterion_id!r}: green revision is not equal to or "
            f"a git descendant of red revision "
            f"(red={red_revision}, green={green_revision})"
        )


def assertion_level_red(record: Record) -> bool:
    """Ask tuner whether red failed at assertion level.

    The import stays inside this function so ``orchestra --help`` does not
    import tuner. A missing import raises OracleAdapterUnavailable.
    """
    try:
        from orchestra.tuner.authoring.oracle_red import is_assertion_level_red
    except ImportError as exc:
        raise OracleAdapterUnavailable(
            "tuner is not importable; task close needs tuner to "
            "classify assertion-level red for oracle-backed acceptances"
        ) from exc
    return bool(is_assertion_level_red(record))


def _approved_amendment_covers_tree(
    amendments: list[Record],
    tree_hashes: dict[str, str],
) -> bool:
    """True when an active approved amendment's new_hashes equal tree hashes."""
    for record in amendments:
        payload = planning_payload(record)
        if str(payload.get("status") or "") != "approved":
            continue
        try:
            new_hashes = parse_hashes(payload.get("new_hashes"))
        except ValueError as exc:
            raise CloseRefused(
                f"approved oracle-amendment {record['id']!r} has invalid new_hashes: {exc}"
            ) from exc
        if new_hashes and new_hashes == tree_hashes:
            return True
    return False


def criterion_problem(criteria: Sequence[CriterionRequest], acceptance_ids: Sequence[str]) -> str:
    ids = list(acceptance_ids)
    for entry in criteria:
        criterion_id = entry.get("criterion_id")
        if criterion_id not in ids:
            return f"criteria entry {criterion_id!r} is not in acceptance_ids {ids}"
        method = entry.get("method")
        if method is None:
            return "criteria entry missing field: 'method'"
        if method in RUNNER_METHODS:
            if not entry.get("check_run_id"):
                return (
                    f"criteria entry {criterion_id!r} method={method!r} must "
                    "reference a runner-produced check_run_id (from "
                    "the check runner); do not invent pass/fail"
                )
            if not entry_has(entry, "result"):
                return (
                    f"criteria entry {criterion_id!r} method={method!r} must "
                    "copy result from the runner check-run"
                )
            if entry_has(entry, "signed_by"):
                return (
                    f"criteria entry {criterion_id!r} method={method!r} must "
                    "not carry signed_by; reference check_run_id only"
                )
            if method == "check" and entry_has(entry, "revision"):
                return (
                    f"criteria entry {criterion_id!r} method={method!r} must "
                    "not carry revision/signed_by; reference check_run_id only"
                )
            if (
                method == "tdd"
                and entry_has(entry, "revision")
                and not entry.get("red_check_run_id")
            ):
                return (
                    f"criteria entry {criterion_id!r} method=tdd must not "
                    "carry revision without red-first fields "
                    "(red_check_run_id); reference check_run_id only or "
                    "include red evidence"
                )
        elif method == "manual":
            for field in ("result", "revision"):
                if not entry_has(entry, field):
                    return f"criteria entry missing field: '{field}'"
            if entry.get("check_run_id"):
                return f"criteria entry {criterion_id!r} method=manual must not carry check_run_id"
        else:
            return f"criteria entry {criterion_id!r} has unknown method {method!r}"
    return ""


def _tuner_not_importable(claim_id: str) -> CloseRefused:
    return CloseRefused(
        f"tuner is not importable; cannot run verdict or recheck for claim {claim_id!r}"
    )


def _claim_ids_at_revision(cwd: Path, revision: str, claim_id: str) -> set[str]:
    try:
        from orchestra.tuner.plugins.manifest import (
            ManifestError,
            ManifestMissing,
            ManifestUnreadable,
            load_manifest,
        )
    except ImportError as exc:
        raise _tuner_not_importable(claim_id) from exc

    try:
        manifest = load_manifest(cwd, revision)
    except ManifestError as exc:
        message = str(exc)
        if isinstance(exc, ManifestMissing):
            raise CloseRefused("claim manifest is missing") from exc
        if isinstance(exc, ManifestUnreadable):
            raise CloseRefused(f"claim manifest is unreadable or invalid: {message}") from exc
        raise CloseRefused(f"claim manifest is invalid: {message}") from exc
    ids = [claim.id.strip() for claim in manifest.claims]
    if not all(ids) or len(set(ids)) != len(ids):
        raise CloseRefused("claim manifest is invalid: claim ids must be non-empty and unique")
    return set(ids)


def _run_tuner_claim_gate(claim_id: str, *, cwd: Path, revision: str) -> None:
    """Refuse unless tuner verdict and recheck both pass for the claim.

    Imports stay inside this function so ``orchestra --help`` does not import
    tuner. A missing import raises an error that names tuner.
    """
    try:
        from orchestra.tuner.evidence.binding import recheck
        from orchestra.tuner.evidence.verdict import run_verdict
    except ImportError as exc:
        raise _tuner_not_importable(claim_id) from exc
    failed: list[str] = []
    details: list[str] = []
    try:
        verdict = run_verdict(cwd, revision, None, [claim_id])
    except Exception as exc:
        failed.append("verdict")
        details.append(f"verdict: {exc}")
    else:
        if not _is_pass_result(verdict):
            failed.append("verdict")
    try:
        outcome = recheck(cwd, claim_id)
    except Exception as exc:
        failed.append("recheck")
        details.append(f"recheck: {exc}")
    else:
        if not _is_pass_result(outcome):
            failed.append("recheck")
    if failed:
        clocks = " and ".join(failed)
        suffix = f" ({'; '.join(details)})" if details else ""
        raise CloseRefused(
            f"tuner {clocks} refused for claim {claim_id!r} at revision {revision!r}{suffix}"
        )


def _is_pass_result(value: object) -> bool:
    return _is_object(value) and value.get("result") == "pass"


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def _enforce_claim_gates(
    criteria: list[CriterionRequest],
    *,
    green_by_criterion: dict[JsonValue, CheckRun],
    cwd: Path,
    acceptances: Mapping[str, Acceptance],
) -> None:
    """Manifest-backed acceptances need tuner verdict and recheck on done.

    The claim id comes only from the acceptance payload field ``claim``.
    An acceptance that cannot be loaded refuses, and so does a claim id
    that the manifest does not list. An empty claim is not gated.
    """
    claim_ids_by_revision: dict[str, set[str]] = {}
    for entry in criteria:
        criterion_id = entry.get("criterion_id")
        acceptance = acceptances[entry["criterion_id"]]
        claim_id = (acceptance.claim or "").strip()
        if not claim_id:
            continue
        revision: object = None
        green = green_by_criterion.get(criterion_id)
        if green is not None:
            revision = green.revision
        if not revision:
            revision = entry.get("revision")
        if not revision:
            raise CloseRefused(
                f"criterion {criterion_id!r}: claim {claim_id!r} requires "
                "a close revision for tuner verdict"
            )
        revision = str(revision)
        if revision not in claim_ids_by_revision:
            claim_ids_by_revision[revision] = _claim_ids_at_revision(cwd, revision, claim_id)
        if claim_id not in claim_ids_by_revision[revision]:
            raise CloseRefused(
                f"criterion {criterion_id!r}: claim {claim_id!r} is not "
                "listed in .tuner/manifest.json"
            )
        _run_tuner_claim_gate(claim_id, cwd=cwd, revision=revision)


def _enforce_oracle_gates(
    entry: CriterionRequest,
    *,
    green: CheckRun,
    red: CheckRun | None,
    cwd: Path,
    acceptance: Acceptance,
    project: Project,
) -> None:
    criterion_id = entry["criterion_id"]
    try:
        frozen = parse_freeze(acceptance.oracle_fields())
    except ValueError as exc:
        raise CloseRefused(f"criterion {criterion_id!r}: incomplete oracle freeze: {exc}") from exc

    if entry["method"] == "tdd":
        if red is None:
            raise CloseRefused(f"criterion {criterion_id!r}: frozen tdd requires red evidence")
        try:
            assertion_red = assertion_level_red(red.record)
        except OracleAdapterUnavailable as exc:
            raise CloseRefused(f"criterion {criterion_id!r}: {exc}") from exc
        if not assertion_red:
            raise CloseRefused(
                f"criterion {criterion_id!r}: oracle-backed tdd requires "
                "assertion-level red (fail with assertion failure); "
                "import/collection-only red is refused"
            )

        failing_nodes = red.failing_node_ids
        test_ids = acceptance.test_ids or ()
        if not failing_nodes or any(node not in test_ids for node in failing_nodes):
            raise CloseRefused(
                f"criterion {criterion_id!r}: assertion red must identify frozen test ids"
            )

    green_revision = green.revision
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", green_revision):
        raise CloseRefused(
            f"criterion {criterion_id!r}: green revision must be a pinned commit for the freeze check"
        )

    try:
        tree = tree_oracle_hashes(cwd, str(green_revision), frozen)
    except FileNotFoundError as exc:
        raise CloseRefused(
            f"criterion {criterion_id!r}: oracle file missing at green "
            f"revision {green_revision!r}: {exc}"
        ) from exc
    except ToolError as exc:
        raise CloseRefused(
            f"criterion {criterion_id!r}: cannot read oracle files at green "
            f"revision {green_revision!r}: {exc.stderr.strip() or exc}"
        ) from exc

    if tree == frozen:
        return

    amendments = _oracle_amendments(project, acceptance.record)
    if _approved_amendment_covers_tree(amendments, tree):
        return

    raise CloseRefused(
        f"criterion {criterion_id!r}: oracle hash drift at green revision "
        f"{green_revision!r} without an approved oracle-amendment whose "
        "new_hashes match the tree (freeze hashes are the close authority)"
    )


def _oracle_amendments(project: Project, acceptance: Record) -> list[Record]:
    refs = {acceptance["id"], str(acceptance["subject"])}
    return [
        record
        for record in project.list("tuner:oracle-amendment")
        if record.get("lifecycle_state") in (None, "active")
        and str(planning_payload(record).get("acceptance")) in refs
    ]


def _phase_record(project: Project, slug: str) -> Record:
    record = current_phase(slug, project.records())
    if record is None:
        raise LookupError(f"phase {slug!r} not found")
    return record


def _oracle_policy(project: Project, acceptance: Acceptance) -> OraclePolicy:
    fields = acceptance.oracle_fields()
    phase_payload = None
    phase = acceptance.phase
    if (
        "oracle_policy" not in fields
        and "test_ids" not in fields
        and "oracle_hashes" not in fields
        and phase
    ):
        try:
            phase_payload = planning_payload(_phase_record(project, phase))
        except (LookupError, StoreBindingError, StoreError, OSError) as exc:
            raise CloseRefused(f"phase {phase!r} policy unavailable: {exc}") from exc
    try:
        return resolve_oracle_policy(fields, phase_payload)
    except ValueError as exc:
        raise CloseRefused(
            f"criterion {acceptance.id!r}: incomplete oracle freeze or invalid policy: {exc}"
        ) from exc


def _enforce_close_gates(
    project: Project,
    criteria: Sequence[CriterionRequest],
    *,
    acceptance_ids: Sequence[str],
    cwd: Path,
    transition: str,
    has_finding: bool,
) -> None:
    if transition != "done":
        return
    acceptances: dict[str, Acceptance] = {}
    for aid in acceptance_ids:
        try:
            acceptances[aid] = read_acceptance(project.get(aid, "score:acceptance"))
        except (LookupError, StoreBindingError, StoreError, OSError) as exc:
            raise CloseRefused(f"criterion {aid!r}: acceptance could not be loaded: {exc}") from exc
    policies = {aid: _oracle_policy(project, acceptance) for aid, acceptance in acceptances.items()}
    passed_ids = {entry["criterion_id"] for entry in criteria if _entry_passed(entry)}
    for aid, acceptance in acceptances.items():
        if acceptance.method == "tdd" and aid not in passed_ids:
            raise CloseRefused(f"criterion {aid!r}: TDD close requires a passing criterion")
    green_by_criterion: dict[JsonValue, CheckRun] = {}
    for entry in criteria:
        aid = entry["criterion_id"]
        _match_field(
            criterion_id=aid,
            label="acceptance",
            field="method",
            requested=entry["method"],
            stored=acceptances[aid].method,
        )
        if entry.get("method") not in RUNNER_METHODS:
            continue
        green_by_criterion[entry.get("criterion_id")] = _resolve_green_check_run(
            entry, project=project
        )
    _enforce_claim_gates(
        list(criteria),
        green_by_criterion=green_by_criterion,
        cwd=cwd,
        acceptances=acceptances,
    )

    for entry in criteria:
        if not _entry_passed(entry) or entry.get("method") not in RUNNER_METHODS:
            continue
        green = green_by_criterion[entry["criterion_id"]]
        frozen = policies[entry["criterion_id"]] == "frozen"
        red = None
        if entry["method"] == "tdd" and (
            frozen or any(f.startswith("red_") for f in entry["_provided_fields"])
        ):
            red = _resolve_red_check_run(entry, project=project)
            _enforce_red_first_from_store(
                entry,
                green=green,
                red=red,
                cwd=cwd,
            )
        if frozen:
            _enforce_oracle_gates(
                entry,
                green=green,
                red=red,
                cwd=cwd,
                acceptance=acceptances[entry["criterion_id"]],
                project=project,
            )

    unmet = [aid for aid in acceptance_ids if aid not in passed_ids]
    if unmet and not has_finding:
        raise CloseRefused(
            "closing to done with unmet or unverified criterion(s) "
            f"{unmet} and no finding -- refusing. Either resolve those "
            "criteria first, or supply `finding` (claim, basis, "
            "invalidated_when, body) to close anyway."
        )


def decide_close(
    project: Project,
    criteria: Sequence[CriterionRequest],
    *,
    acceptance_ids: Sequence[str],
    cwd: Path,
    transition: str = "done",
    has_finding: bool = False,
) -> CloseDecision:
    problem = criterion_problem(criteria, acceptance_ids)
    if problem:
        return CloseRefusal(problem)
    try:
        _enforce_close_gates(
            project,
            criteria,
            acceptance_ids=acceptance_ids,
            cwd=cwd,
            transition=transition,
            has_finding=has_finding,
        )
    except CloseRefused as exc:
        return CloseRefusal(str(exc))
    return CloseApproval()


@dataclass(frozen=True)
class Closure:
    state: str
    code: int
    reasons: tuple[str, ...]
    question_id: str = ""


def _earlier_red_id(project: Project, criterion: str, green_id: str) -> str:
    runs = read_check_runs(project.records())
    green = next(run.record for run in runs if run.id == green_id)
    earlier = [
        run.record
        for run in runs
        if run.criterion_id == criterion
        and run.result == "fail"
        and run.id != green_id
        and record_order(run.record) < record_order(green)
    ]
    newest = latest_record(earlier)
    return newest["id"] if newest is not None else ""


def _criterion_request(project: Project, check: land_task.CheckResult) -> CriterionRequest:
    acceptance = read_acceptance(project.get(check.acceptance_id, "score:acceptance"))
    green = read_check_run(project.get(check.check_run_id, "tuner:check-run"))
    method = acceptance.method
    provided = ["criterion_id", "method", "result"]
    request: CriterionRequest = {
        "criterion_id": check.acceptance_id,
        "method": method,
        "result": green.result,
        "revision": "",
        "signed_by": "",
        "check_run_id": "",
        "red_check_run_id": "",
        "red_result": "",
        "red_runner": "",
        "red_revision": "",
        "red_diff_sha256": "",
        "red_body": "",
        "red_failing_node_ids": "",
        "runner": "",
        "_provided_fields": provided,
    }
    if method == "manual":
        request["revision"] = green.revision
        request["signed_by"] = green.signed_by
        provided += ["revision", "signed_by"]
        return request
    request["check_run_id"] = check.check_run_id
    provided.append("check_run_id")
    if method != "tdd" or _oracle_policy(project, acceptance) != "frozen":
        return request
    red = _earlier_red_id(project, check.acceptance_id, check.check_run_id)
    if red:
        request["red_check_run_id"] = red
        request["revision"] = green.revision
        provided += ["red_check_run_id", "revision"]
    return request


def _decide_landed(
    project: Project, checks: Sequence[land_task.CheckResult], cwd: Path
) -> CloseDecision:
    try:
        requests = [_criterion_request(project, check) for check in checks]
    except CloseRefused as exc:
        return CloseRefusal(str(exc))
    return decide_close(
        project, requests, acceptance_ids=[check.acceptance_id for check in checks], cwd=cwd
    )


def close(
    project: Project,
    landed: land_task.LandedTask,
    verified: frozenset[str],
    *,
    verification: VerificationRun | None = None,
) -> Closure:
    item = land_task.in_progress_item(project, landed.task)
    tree = Path(item.write_root or project.project_root)
    if wave.is_closing_task(project.records(), landed.phase, item.record):
        from orchestra.conductor.tasks.verification_run import run_closing_checks

        result = verification if verification is not None else run_closing_checks(project, landed)
        if result.refusal:
            return Closure("in_progress", CODE_FAILED, (result.refusal,))
        landed = replace(landed, checks=result.checks)
        verified = verified | result.verified
    reasons: list[str] = []
    failed = False
    pending = False
    question_id = ""

    if landed.evidence_result != "pass":
        reasons.append(f"evidence result is {landed.evidence_result}")
        failed = True
    if landed.needs_human:
        reasons.append("the executor reported needs_human; a human must resolve it")
        pending = True
    elif landed.verdict != "pass":
        reasons.append(f"evidence verdict is {landed.verdict}, not pass")
        failed = True
    for check in landed.checks:
        if check.exit_code == MANUAL_EXIT:
            reasons.append(f"{check.subject}: manual acceptance needs a human sign-off")
            pending = True
        elif check.exit_code != 0:
            reasons.append(f"{check.subject}: {check.message or 'check failed'}")
            failed = True

    blueprint = current_blueprint(project.records(), landed.phase)
    required = item.requirements
    if blueprint is None:
        if not landed.checks and not required:
            reasons.append("no acceptance check ran and the task names no requirement")
            failed = True
        if not failed and not pending:
            unverified = [r for r in required if r not in verified]
            if unverified:
                reasons.append(f"requirements not verified: {', '.join(unverified)}")
                failed = True
    elif not failed and not pending:
        broken = run_task_checks(
            project,
            tree,
            phase=landed.phase,
            effort=blueprint.effort,
            base=wave.phase_branch(project, landed.phase),
            revision=landed.revision,
            work_item=item,
        )
        reasons.extend(broken)
        failed = bool(broken)
    if not failed and not pending and landed.checks:
        decision = _decide_landed(project, landed.checks, tree)
        if isinstance(decision, CloseRefusal):
            reasons.append(decision.reason)
            failed = True

    if failed or pending:
        return Closure(
            "in_progress",
            CODE_FAILED if failed else CODE_PENDING_HUMAN,
            tuple(reasons),
            question_id,
        )
    project.update(item.id, record_type="score:work-item", transition="done")
    return Closure("done", CODE_DONE, (), question_id)

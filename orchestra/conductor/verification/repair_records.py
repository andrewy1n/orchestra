from __future__ import annotations

import shlex
from pathlib import Path
from typing import ClassVar

from orchestra.canon.check_run import CHECK_RUN_TYPE
from orchestra.canon.job import refuse_job_write
from orchestra.canon.lifecycle import is_inactive
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.score.planning.phase import current_phase_model
from orchestra.score.planning.repair import (
    NO_FIX_RESOLUTIONS,
    PYTHON_TEST_ID,
    REPAIR_TYPE,
    Repair,
    read_repair,
)
from orchestra.tools import Git
from orchestra.tools.cli_tool import CliTool


class _ReproShell(CliTool):
    executable: ClassVar[str] = "sh"


class _ReproPytest(CliTool):
    executable: ClassVar[str] = "uv"


def open_repair(
    project: Project,
    subject: str,
    *,
    title: str,
    source: str,
    observed: str,
    expected: str,
    fields: JsonObject,
) -> Record:
    body = f"## Observed\n\n{observed.strip()}\n\n## Expected\n\n{expected.strip()}\n"
    return project.create(
        record_type=REPAIR_TYPE,
        subject=subject,
        payload={**fields, "title": title, "source": source},
        body=body,
    )


def _open_record(project: Project, subject: str) -> Repair:
    record = project.find(REPAIR_TYPE, subject)
    if record is None or record["lifecycle_state"] != "active":
        raise ValueError(f"unknown repair {subject!r}")
    repair = read_repair(record)
    if repair.resolution is not None:
        raise ValueError(f"repair {subject!r} is closed")
    return repair


def _update(project: Project, repair: Repair, payload: JsonObject) -> Record:
    return project.update(
        repair.record["id"], payload=payload, expected_revision=repair.record["revision"]
    )


def resolve_repair(
    project: Project, subject: str, resolution: str, reason: str, *, duplicate_of: str | None = None
) -> Record:
    if resolution not in NO_FIX_RESOLUTIONS:
        raise ValueError(f"invalid resolution {resolution!r}")
    if not reason.strip():
        raise ValueError("resolution needs a reason")
    payload: JsonObject = {"resolution": resolution, "resolution_reason": reason.strip()}
    if duplicate_of is not None:
        payload.update({"duplicate_of": duplicate_of})
    return _update(project, _open_record(project, subject), payload)


def approve_exception(project: Project, subject: str, reason: str, *, approver: str) -> Record:
    if not reason.strip() or not approver.strip():
        raise ValueError("exception needs a reason and approver")
    return _update(
        project,
        _open_record(project, subject),
        {
            "exception": reason.strip(),
            "exception_approved_by": approver.strip(),
        },
    )


def _run_payload(repair: Repair, subject: str, revision: str) -> JsonObject:
    return {
        "repair": repair.subject,
        "criterion_id": subject,
        "revision": revision,
        "effort": repair.effort or "",
    }


def reproduce(
    project: Project,
    root: Path,
    subject: str,
    *,
    test: str | None = None,
    command: str | None = None,
) -> Record:
    refuse_job_write(project.project_root)
    repair = _open_record(project, subject)
    if (test is None) == (command is None):
        raise ValueError("choose exactly one test ID or command")
    git = Git(root)
    revision = git.head()
    if git.status_porcelain():
        raise ValueError("reproduce needs a clean worktree at HEAD")
    if test is not None:
        if not PYTHON_TEST_ID.fullmatch(test):
            raise ValueError("reproduce needs one Python test ID")
        argv = ["run", "pytest", "--", test]
        attempt = _ReproPytest(root, timeout=300).attempt_tree(argv, None)
        description = shlex.join(["uv", *argv])
    else:
        if command is None or not command.strip():
            raise ValueError("reproduce needs a non-empty command")
        attempt = _ReproShell(root, timeout=300).attempt_tree(["-c", command], None)
        description = command
    if git.head() != revision:
        raise ValueError("HEAD changed during reproduce")
    mode = "blocked" if attempt.returncode is None else ("fail" if attempt.returncode else "pass")
    run_subject = f"repair:{subject}"
    payload = {
        **_run_payload(repair, run_subject, revision),
        "method": "check",
        "signed_by": "repair reproduce",
        "result": mode,
        "runner": description,
        "timed_out": attempt.timed_out,
    }
    if attempt.returncode is not None:
        payload.update({"exit_code": attempt.returncode})
    run = project.create(
        record_type=CHECK_RUN_TYPE,
        subject=run_subject,
        payload=payload,
        body=f"$ {description}\n\n{attempt.stdout}{attempt.stderr}",
    )
    if mode == "fail":
        _update(project, repair, {"repro": run["id"]})
    return run


def sign_off(
    project: Project, subject: str, *, phase: str, revision: str, signed_by: str, reason: str = ""
) -> Record:
    refuse_job_write(project.project_root)
    repair = _open_record(project, subject)
    if not revision.strip():
        raise ValueError("sign-off needs a revision")
    signer = signed_by.strip()
    if not signer:
        raise ValueError("sign-off needs a signer")
    linked = current_phase_model(phase, project.list("score:phase"))
    if (
        linked is None
        or is_inactive(linked.record["lifecycle_state"])
        or subject not in linked.repairs
    ):
        raise ValueError(f"phase {phase!r} does not link repair {subject!r}")
    run_subject = f"{phase}:repair-{subject}"
    payload = {
        **_run_payload(repair, run_subject, revision),
        "effort": linked.effort,
        "method": "manual",
        "result": "pass",
        "signed_by": signer,
        "phase": phase,
        "trigger": "phase-verify",
    }
    return project.create(
        record_type=CHECK_RUN_TYPE, subject=run_subject, payload=payload, body=reason.strip()
    )

"""Host hooks: inject the handoff at start, block on new errors at stop, check each edit."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, TextIO, TypeGuard

from orchestra.canon.backend import open_backend
from orchestra.canon.job import inside_job
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.canon.validation import ErrorOwner, ValidationErrors
from orchestra.canon.workspace import Access, StoreNotReady, Workspace, data_dir
from orchestra.stage.hook_client import state_dir

if TYPE_CHECKING:
    from orchestra.conductor.verification.levels.runner import CheckOutcome

PROTOCOL = (
    "This project keeps its state as canon records. Views are derived: edit "
    "records, not view output. Capture at the event with `canon`. Render views "
    "with `orchestra handoff`, `orchestra view plan|status|verification` and "
    "`orchestra brief <work-item>`. Before you finish, run `canon validate` "
    "and fix every error."
)

HOOK_CONTEXT_BUDGET = 9000
MAX_HOOK_CONSTRAINTS = 20
MAX_CONSTRAINT_STATEMENT_CHARS = 220

CLAUDE = "--claude"
CURSOR = "--cursor"
OPENCODE = "--opencode"


def _is_json_object(value: object) -> TypeGuard[JsonObject]:
    return isinstance(value, dict)


def _is_json_array(value: object) -> TypeGuard[list[JsonValue]]:
    return isinstance(value, list)


def read_hook_input(stream: TextIO) -> JsonObject:
    value: object = json.load(stream)
    if not _is_json_object(value):
        raise ValueError("expected a JSON object")
    return value


def _root_from_hook(data: JsonObject, fmt: str) -> Path:
    if fmt == CLAUDE:
        cwd = data.get("cwd")
        start = Path(cwd) if isinstance(cwd, str) and cwd else Path.cwd()
    else:
        roots = data.get("workspace_roots")
        first_root = roots[0] if isinstance(roots, list) and roots else None
        start = Path(first_root) if isinstance(first_root, str) else Path.cwd()
    return start.resolve()


def _open_project(root: Path, access: Access) -> Project | None:
    try:
        return Workspace.resolve(
            root, access=access, allow_missing_replica=access is Access.WRITE
        ).open()
    # nosemgrep: orchestra.fail-loud-except -- a hook does nothing where there is no usable store
    except StoreNotReady:
        return None


def baseline_path(root: Path, data: JsonObject) -> Path | None:
    session = data.get("session_id") or data.get("conversation_id")
    if not session:
        return None
    key = hashlib.sha256(f"{root}\0{session}".encode()).hexdigest()[:24]
    return state_dir() / f"{key}.json"


def _write_json(path: Path, value: JsonObject) -> None:
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def _read_json(path: Path) -> JsonValue:
    try:
        value: JsonValue = json.loads(path.read_text())
    # nosemgrep: orchestra.fail-loud-except -- an unreadable file reads as no baseline, so the check runs in full
    except (OSError, ValueError):
        return None
    return value


def _string_list(value: JsonValue) -> list[str] | None:
    if not isinstance(value, list):
        return None
    strings = [item for item in value if isinstance(item, str)]
    return strings if len(strings) == len(value) else None


def _load_snapshot(path: Path) -> tuple[str, str, int, ValidationErrors] | None:
    value = _read_json(path)
    if not isinstance(value, dict):
        return None
    token, schemas, rows = value.get("token"), value.get("schemas"), value.get("errors")
    history = value.get("history")
    if (
        not isinstance(token, str)
        or not isinstance(schemas, str)
        or not isinstance(rows, list)
        or not isinstance(history, int)
        or isinstance(history, bool)
    ):
        return None
    errors: ValidationErrors = {}
    for row in rows:
        if not isinstance(row, list) or len(row) != 2:
            return None
        key, messages = row
        owner: ErrorOwner
        if isinstance(key, str) or key is None:
            owner = key
        elif (
            isinstance(key, list)
            and len(key) == 2
            and isinstance(key[0], str)
            and isinstance(key[1], str)
        ):
            owner = (key[0], key[1])
        else:
            return None
        bucket = _string_list(messages)
        if bucket is None or owner in errors:
            return None
        errors[owner] = bucket
    return token, schemas, history, errors


def _save_baseline(project: Project, root: Path, data: JsonObject) -> None:
    path = baseline_path(root, data)
    if path is None:
        return
    warning = "Session baseline unavailable; session-end checks all store errors"
    try:
        path.unlink(missing_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        store_key = hashlib.sha256(os.fsencode(data_dir(project).resolve())).hexdigest()
        snapshot_path = path.parent / f"validation-{store_key}.json"
        saved = _load_snapshot(snapshot_path)
        changes = (
            project.validate_incremental(saved[0], saved[1], saved[2])
            if saved is not None
            else None
        )
        if saved is None or changes is None:
            changes = project.validation_snapshot()
            errors = changes.errors
        else:
            errors = saved[3]
            for owner, bucket in changes.errors.items():
                if bucket:
                    errors[owner] = bucket
                else:
                    errors.pop(owner, None)
        baseline_errors: list[JsonValue] = [
            *sorted({error for bucket in errors.values() for error in bucket})
        ]
        _write_json(
            path,
            {
                "token": changes.token,
                "schemas": changes.schemas,
                "history": changes.history,
                "errors": baseline_errors,
            },
        )
        warning = "Validation snapshot unavailable"
        rows: list[JsonValue] = []
        for owner, bucket in errors.items():
            key: JsonValue = [*owner] if isinstance(owner, tuple) else owner
            messages: list[JsonValue] = [*bucket]
            rows.append([key, messages])
        _write_json(
            snapshot_path,
            {
                "token": changes.token,
                "schemas": changes.schemas,
                "history": changes.history,
                "errors": rows,
            },
        )
    except Exception as exc:  # noqa: BLE001 -- a hook prints the failure and goes on
        print(f"{warning}: {exc}", file=sys.stderr)


def _load_baseline(root: Path, data: JsonObject) -> tuple[str | None, set[str] | None]:
    path = baseline_path(root, data)
    value = _read_json(path) if path is not None else None
    if _is_json_array(value):
        return None, {str(item) for item in value}
    if isinstance(value, dict):
        token = value.get("token")
        errors = _string_list(value.get("errors"))
        if errors is not None:
            return token if isinstance(token, str) else None, set(errors)
    return None, None


def _baseline_history(root: Path, data: JsonObject) -> int | None:
    path = baseline_path(root, data)
    value = _read_json(path) if path is not None else None
    history = value.get("history") if isinstance(value, dict) else None
    return history if isinstance(history, int) and not isinstance(history, bool) else None


def _baseline_schemas(root: Path, data: JsonObject) -> str:
    path = baseline_path(root, data)
    value = _read_json(path) if path is not None else None
    schemas = value.get("schemas") if isinstance(value, dict) else None
    return schemas if isinstance(schemas, str) else ""


def _constraint_lines(records: list[Record], dormant: list[str]) -> list[str]:
    from orchestra.stage.handoff import hook_constraints

    items, total = hook_constraints(records, MAX_HOOK_CONSTRAINTS, dormant)
    if not items:
        return []
    lines = ["", "Active constraints:"]
    for item in items:
        statement = item.statement.strip()
        if len(statement) > MAX_CONSTRAINT_STATEMENT_CHARS:
            statement = statement[:MAX_CONSTRAINT_STATEMENT_CHARS].rstrip() + "…"
        lines.append(f"- **{item.subject}**: {statement}")
    if total > len(items):
        lines.append(f"(+{total - len(items)} more not shown)")
    return lines


def _assemble_start(
    constraint_lines: list[str], sections: list[tuple[str, str]], dormant: list[str]
) -> str:
    def build(shown: list[str], omitted: list[str]) -> str:
        parts = [
            PROTOCOL,
            *constraint_lines,
            "",
            "\n\n".join(["# Project Handoff", *shown]),
        ]
        if omitted:
            parts.extend(
                [
                    "",
                    f"Not shown: {', '.join(omitted)}. Run `orchestra handoff --effort <slug>`.",
                ]
            )
        if dormant:
            parts.extend(["", f"Dormant: {', '.join(dormant)}. Run `orchestra handoff`."])
        parts.extend(["", "Other views: `orchestra view plan|status|verification`."])
        return "\n".join(parts).strip() + "\n"

    count = 0
    while count < len(sections):
        shown = [text for _, text in sections[: count + 1]]
        omitted = [name for name, _ in sections[count + 1 :]]
        if len(build(shown, omitted)) > HOOK_CONTEXT_BUDGET:
            break
        count += 1
    return build(
        [text for _, text in sections[:count]],
        [name for name, _ in sections[count:]],
    )


def _wrap_context(fmt: str, event: str, ctx: str) -> JsonObject:
    if fmt == CLAUDE:
        return {
            "hookSpecificOutput": {
                "hookEventName": event,
                "additionalContext": ctx,
            }
        }
    return {"additional_context": ctx}


def _close_sweep(project: Project, root: Path) -> list[str]:
    from orchestra.conductor.landing.github_pr import github_client
    from orchestra.conductor.phases.progress import close
    from orchestra.tools.git import Git

    try:
        if not close.landed_phases(project):
            return []
        repo = Git(root).primary_checkout()
        results = close.close_all(project, repo, github_client(repo), root)
    except Exception as exc:  # noqa: BLE001 -- the failure is returned as a sweep line
        return [f"Close sweep failed: {exc}"]
    lines: list[str] = []
    for item in results:
        if isinstance(item, str):
            lines.append(f"Close sweep failed: {item}")
        elif item.actions:
            lines.append(f"Closed phase {item.phase}: pull request {item.number} merged.")
            if item.milestone is not None and item.milestone.unmet:
                lines.append(
                    f"Milestone {item.milestone.milestone} has unmet exit criteria: "
                    + "; ".join(item.milestone.unmet)
                )
        elif item.refusals:
            lines.append(f"Close refused for phase {item.phase}: " + "; ".join(item.refusals))
    return lines


def _upkeep(project: Project, root: Path) -> list[str]:
    backend = open_backend(project.store_path)
    backend.sync()
    if backend.backup_due(timedelta(hours=24)):
        backend.backup()
    return _close_sweep(project, root)


def _start_context(project: Project, root: Path, data: JsonObject, sweep: list[str]) -> str:
    from orchestra.conductor.phases.progress.phase_progress import open_phase_progress
    from orchestra.stage.handoff import hook_handoff_sections
    from orchestra.views import render as views

    records = views.load_records(project)
    _save_baseline(project, root, data)
    dormant = sorted(
        name for name, status in views.effort_statuses(records).items() if status == "dormant"
    )
    ctx = _assemble_start(
        _constraint_lines(records, dormant),
        hook_handoff_sections(records, dormant, open_phase_progress(project, records)),
        dormant,
    )
    if sweep:
        ctx += "\n" + "\n".join(sweep) + "\n"
    return ctx


def cmd_start(fmt: str, data: JsonObject) -> JsonObject | None:
    root = _root_from_hook(data, fmt)
    try:
        project = _open_project(root, Access.WRITE)
        if project is None:
            return None
        sweep = _upkeep(project, root)
        ctx = _start_context(project, root, data, sweep)
    except Exception as exc:  # noqa: BLE001 -- the failure is returned as session context
        ctx = f"orchestra session-start failed: {exc}\n"
    return _wrap_context(fmt, "SessionStart", ctx)


def cmd_stop(fmt: str, data: JsonObject) -> JsonObject | None:
    if fmt == CLAUDE:
        if data.get("stop_hook_active"):
            return {}
    else:
        if data.get("status") != "completed":
            return {}
        loop_count = data.get("loop_count", 0)
        if not isinstance(loop_count, (int, float)):
            raise TypeError(
                f"'>' not supported between instances of '{type(loop_count).__name__}' and 'int'"
            )
        if loop_count > 0:
            return {}
    root = _root_from_hook(data, fmt)
    try:
        project = _open_project(root, Access.READ)
    except Exception as exc:  # noqa: BLE001 -- the failure blocks the stop
        return _block(fmt, f"Session-end store check failed:\n\n{exc}")
    if project is None:
        return None
    try:
        token, baseline = _load_baseline(root, data)
        history = _baseline_history(root, data)
        changes = (
            project.validate_incremental(token, _baseline_schemas(root, data), history)
            if token is not None and history is not None
            else None
        )
        errors = (
            project.validate()
            if changes is None
            else [error for bucket in changes.errors.values() for error in bucket]
        )
    except Exception as exc:  # noqa: BLE001 -- the failure blocks the stop
        return _block(fmt, f"Session-end store check failed:\n\n{exc}")
    if not errors:
        return {}
    earlier = 0
    if baseline is not None:
        new = [error for error in errors if error not in baseline]
        if not new:
            return {}
        earlier = len(errors) - len(new)
        errors = new
    message = "Session-end store check failed:\n\n" + "\n".join(errors)
    if earlier:
        message += (
            f"\n\n({earlier} error(s) already present when this session started are not shown.)"
        )
    return _block(fmt, message)


def _block(fmt: str, message: str) -> JsonObject:
    if fmt == CLAUDE:
        return {"decision": "block", "reason": message}
    return {"followup_message": message}


def _text_field(data: JsonObject, *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value:
            return value
    raise ValueError(f"hook input has no {' or '.join(keys)}")


def _cursor_root(data: JsonObject) -> Path | None:
    listed = data.get("workspace_roots")
    if not isinstance(listed, list):
        return None
    roots = [Path(root).resolve() for root in listed if isinstance(root, str) and root]
    if not roots:
        return None
    tool_input = data.get("tool_input")
    if not _is_json_object(tool_input):
        return roots[0]
    edited = tool_input.get("file_path") or tool_input.get("path")
    if not isinstance(edited, str) or not Path(edited).is_absolute():
        return roots[0]
    target = Path(edited).resolve()
    holding = [root for root in roots if target.is_relative_to(root)]
    return max(holding, key=lambda root: len(root.parts), default=roots[0])


def _edit_start(fmt: str, data: JsonObject) -> Path:
    if fmt == CURSOR:
        root = _cursor_root(data)
        if root is not None:
            return root
    return Path(_text_field(data, "cwd")).resolve()


def _edit_root(start: Path) -> Path:
    from orchestra.tools.git import Git

    git = Git(start)
    return git.root() if git.is_repository() else start


def _edited_file(fmt: str, data: JsonObject) -> Path:
    if fmt == OPENCODE:
        return Path(_text_field(data, "file"))
    tool_input = data.get("tool_input")
    if not _is_json_object(tool_input):
        raise ValueError("hook input has no tool_input object")
    keys = ("file_path", "path") if fmt == CURSOR else ("file_path",)
    return Path(_text_field(tool_input, *keys))


def _edit_section(outcome: CheckOutcome) -> str:
    heading = f"{outcome.check_id}: {outcome.status}"
    if outcome.reason:
        heading += f" ({outcome.reason})"
    tail = outcome.output_tail.rstrip()
    return f"{heading}\n{tail}" if tail else heading


def _edit_feedback(fmt: str, stdin: TextIO) -> str | None:
    from orchestra.conductor.verification.levels.edit import run_edit
    from orchestra.conductor.verification.levels.runner import PASS, SKIP
    from orchestra.config.project_config import CONFIG_PATH

    data = read_hook_input(stdin)
    start = _edit_start(fmt, data)
    root = _edit_root(start)
    if not (root / CONFIG_PATH).exists():
        return None
    run = run_edit(root, start / _edited_file(fmt, data))
    sections = [_edit_section(o) for o in run.outcomes if o.status not in (PASS, SKIP)]
    if not sections:
        return None
    return "\n\n".join(["orchestra edit checks did not pass:", *sections])


def run_edit_hook(fmt: str, stdin: TextIO | None = None) -> int:
    if inside_job():
        return 0
    try:
        text = _edit_feedback(fmt, stdin if stdin is not None else sys.stdin)
    except Exception as exc:  # noqa: BLE001 -- the failure is returned as hook context
        text = f"orchestra edit checks did not pass: hook-edit failed: {type(exc).__name__}: {exc}"
    if text is None:
        return 0
    print(text if fmt == OPENCODE else json.dumps(_wrap_context(fmt, "PostToolUse", text)))
    return 0


def run(command: str, fmt: str, stdin: TextIO | None = None) -> int:
    if inside_job():
        return 0
    try:
        data = read_hook_input(stdin if stdin is not None else sys.stdin)
    except (ValueError, OSError) as exc:
        print(f"{command}: invalid hook input: {exc}", file=sys.stderr)
        return 2
    handler = cmd_start if command == "hook-start" else cmd_stop
    out = handler(fmt, data)
    if out is not None:
        print(json.dumps(out))
    return 0

"""Detached worker entry point for `orchestra deliver start`."""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from pathlib import Path
from types import FrameType

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.workspace import Access, resolve_for_command
from orchestra.conductor.agents.runs import crash_error_kind
from orchestra.conductor.verification.levels import job as levels_job
from orchestra.stage import deliver
from orchestra.stage.deliver.job import write_json
from orchestra.stage.deliver.progress import log_directory
from orchestra.stage.deliver.routing import RunnerFlags
from orchestra.views.cli import architecture_context, render_brief


class _Cancelled(BaseException):
    pass


def _raise_cancelled(signum: int, frame: FrameType | None) -> None:
    raise _Cancelled


def _string_tuple(value: JsonValue, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"invalid {field} in request.json")
    return tuple(item for item in value if isinstance(item, str))


def _cancel_active_levels(repo: Path, phase: str) -> None:
    levels_state = log_directory(repo, phase) / "levels.json"
    if not levels_state.is_file():
        return
    parsed: JsonValue = json.loads(levels_state.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError(f"{levels_state} is not a JSON object")
    levels_run_id = parsed.get("run_id")
    worktree = parsed.get("worktree")
    if not isinstance(levels_run_id, str) or not levels_run_id:
        raise ValueError(f"{levels_state} names no run_id")
    if not isinstance(worktree, str) or not worktree:
        raise ValueError(f"{levels_state} names no worktree")
    target = Path(worktree)
    if target.is_dir():
        levels_job.cancel(target, levels_run_id)


def run(run_dir: Path, driver_fd: int, worker_fd: int) -> int:
    raw: JsonValue = json.loads((run_dir / "request.json").read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("invalid request.json")
    run_id = raw.get("run_id")
    phase = raw.get("phase")
    start_value = raw.get("start")
    repo_value = raw.get("repo")
    runner = raw.get("runner")
    if (
        not isinstance(run_id, str)
        or not isinstance(phase, str)
        or not isinstance(start_value, str)
        or not isinstance(repo_value, str)
        or (runner is not None and not isinstance(runner, str))
    ):
        raise ValueError("invalid fields in request.json")
    flags = RunnerFlags(
        _string_tuple(raw.get("prefer", []), "prefer"),
        _string_tuple(raw.get("exclude", []), "exclude"),
        runner,
    )
    refresh_value = raw.get("refresh_settings", False)
    if not isinstance(refresh_value, bool):
        raise ValueError("invalid refresh_settings in request.json")
    refresh_settings = refresh_value
    start_dir = Path(start_value)
    repo = Path(repo_value)

    started = time.monotonic()
    reason = "crashed"
    exit_code = 2
    ok = False
    result_kind: str | None = None
    url = ""
    blocker = ""
    error_message = ""
    error_kind: str | None = None
    signal.signal(signal.SIGTERM, _raise_cancelled)
    try:
        write_json(
            run_dir / "ready.json",
            {"worker_pid": os.getpid(), "started_at": time.time()},
        )
        workspace = resolve_for_command(start_dir, Access.WRITE)
        delivered = deliver.deliver(
            workspace,
            repo,
            phase,
            cwd=repo,
            stream=sys.stderr,
            render_brief=render_brief,
            architecture_context=architecture_context,
            flags=flags,
            acquire_lock=False,
            refresh_settings=refresh_settings,
        )
        reason = "completed"
        exit_code = 1 if delivered.blocked else 0
        ok = not delivered.blocked
        result_kind = delivered.result
        url = delivered.url
        blocker = delivered.blocker
    except _Cancelled:
        reason = "cancelled"
        error_message = f"{phase}: deliver run was cancelled"
        try:
            _cancel_active_levels(repo, phase)
        except (OSError, RuntimeError, ValueError) as error:
            error_message = f"{error_message}; cannot cancel the levels run: {error}"
    except Exception as error:  # noqa: BLE001 -- recorded as the crash of the run
        error_kind = crash_error_kind(error)
        error_message = f"{phase}: {error}"
        print(f"{type(error).__name__}: {error}", file=sys.stderr, flush=True)
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        payload: JsonObject = {
            "run_id": run_id,
            "phase": phase,
            "reason": reason,
            "ok": ok,
            "exit_code": exit_code,
            "duration_s": time.monotonic() - started,
        }
        if result_kind is not None:
            payload["result"] = result_kind
            payload["url"] = url
            payload["blocker"] = blocker
        if error_message:
            payload["error"] = error_message
        if error_kind is not None:
            payload["error_kind"] = error_kind
        write_json(run_dir / "result.json", payload)
        os.close(driver_fd)
        os.close(worker_fd)
    return 0


def main() -> int:
    if len(sys.argv) != 4:
        print(
            "usage: python -m orchestra.stage.deliver.worker <run-dir> <driver-fd> <worker-fd>",
            file=sys.stderr,
            flush=True,
        )
        return 2
    return run(Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]))


if __name__ == "__main__":
    raise SystemExit(main())

"""Read milestone run directories, locks, and the latest result beside the phase logs."""

from __future__ import annotations

import fcntl
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.conductor.agents.telemetry import TelemetryError
from orchestra.tools.cli_tool import read_json
from orchestra.tools.git import Git

DRIVER_LOCK = "driver.lock"
WORKER_LOCK = "worker.lock"
RUNS_DIR = "runs"
LATEST_FILE = "latest.json"
MILESTONE_ROOT = Path("orchestra") / "milestone"
CANCELLED_DETAIL = "The run was cancelled."
NO_RESULT_DETAIL = "The worker ended and wrote no result."

MilestoneRunState = Literal["running", "stopped"]


@dataclass(frozen=True, kw_only=True)
class MilestoneRun:
    slug: str
    state: MilestoneRunState
    detail: str = ""

    @property
    def running(self) -> bool:
        return self.state == "running"

    @property
    def stopped(self) -> bool:
        return self.state == "stopped"

    @property
    def stop_detail(self) -> str:
        return self.detail


def milestone_root(repo: Path) -> Path:
    return Git(repo).common_dir() / MILESTONE_ROOT


def milestone_dir(repo: Path, slug: str) -> Path:
    return milestone_root(repo) / slug


def lock_held(path: Path) -> bool:
    if not path.exists() and not path.is_symlink():
        return False
    try:
        descriptor = os.open(path, os.O_RDWR)
    except OSError as exc:
        raise TelemetryError(f"{path}: cannot read lock: {exc}") from exc
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False
    except OSError as exc:
        raise TelemetryError(f"{path}: cannot check lock: {exc}") from exc
    finally:
        os.close(descriptor)


def milestone_runs(repo: Path) -> dict[str, MilestoneRun]:
    """Return the running or stopped milestone deliveries, keyed by slug."""
    root = _root(repo)
    if root is None:
        return {}
    found: dict[str, MilestoneRun] = {}
    for directory in sorted(_directories(root), key=lambda path: path.name):
        slug = directory.name
        if lock_held(directory / DRIVER_LOCK):
            _latest_run(directory)
            found[slug] = MilestoneRun(slug=slug, state="running")
            continue
        ended = _latest_run(directory)
        if ended is None:
            continue
        state, detail = ended
        if state is None:
            continue
        found[slug] = MilestoneRun(slug=slug, state=state, detail=detail)
    return found


def milestone_runs_fingerprint(repo: Path) -> str:
    root = _root(repo)
    if root is None:
        return ""
    lines: list[str] = []
    for directory in sorted(_directories(root), key=lambda path: path.name):
        slug = directory.name
        lines.append(f"milestone/{slug}")
        for name in (DRIVER_LOCK, WORKER_LOCK):
            path = directory / name
            lines.append(f"{slug}/{name}:{_lock_state(path)}:{_stat_token(path)}")
        for path in sorted(directory.rglob("*"), key=lambda item: item.as_posix()):
            if path.is_file() and path.name not in (DRIVER_LOCK, WORKER_LOCK):
                relative = path.relative_to(directory).as_posix()
                lines.append(f"{slug}/{relative}:{_stat_token(path)}")
    return "\n".join(lines)


def _root(repo: Path) -> Path | None:
    if Git(repo).find_primary_checkout() is None:
        return None
    root = milestone_root(repo)
    return root if root.is_dir() else None


def _directories(root: Path) -> list[Path]:
    try:
        return [path for path in root.iterdir() if path.is_dir()]
    except OSError as exc:
        raise TelemetryError(f"{root}: cannot read milestone runs: {exc}") from exc


def _latest_run(directory: Path) -> tuple[MilestoneRunState | None, str] | None:
    run_dir = _latest_run_dir(directory)
    if run_dir is None:
        return None
    result_path = run_dir / "result.json"
    if not result_path.exists():
        if result_path.is_symlink():
            _read_object(result_path)
        return ("stopped", NO_RESULT_DETAIL)
    result = _read_object(result_path)
    reason = result.get("reason")
    outcome = result.get("result")
    if reason == "cancelled" or outcome == "cancelled":
        return ("stopped", CANCELLED_DETAIL)
    if outcome in ("ready", "merged"):
        return (None, "")
    if outcome != "stopped":
        raise TelemetryError(f"{result_path}: invalid milestone result")
    detail = result.get("detail")
    if isinstance(detail, str) and detail:
        return ("stopped", detail)
    if isinstance(reason, str) and reason:
        return ("stopped", reason)
    return ("stopped", "The milestone delivery stopped.")


def _latest_run_dir(directory: Path) -> Path | None:
    latest_path = directory / LATEST_FILE
    if latest_path.exists() or latest_path.is_symlink():
        latest = _read_object(latest_path)
        run_id = latest.get("run_id")
        if not isinstance(run_id, str) or not run_id or Path(run_id).name != run_id:
            raise TelemetryError(f"{latest_path}: invalid run_id")
        run_dir = directory / RUNS_DIR / run_id
        if not run_dir.is_dir():
            raise TelemetryError(f"{latest_path}: unknown run {run_id!r}")
        return run_dir
    runs = directory / RUNS_DIR
    if not runs.is_dir():
        return None
    try:
        directories = sorted(
            (path for path in runs.iterdir() if path.is_dir()),
            key=lambda path: (path.stat().st_mtime_ns, path.name),
        )
    except OSError as exc:
        raise TelemetryError(f"{runs}: cannot read milestone runs: {exc}") from exc
    return directories[-1] if directories else None


def _read_object(path: Path) -> JsonObject:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise TelemetryError(f"{path}: cannot read run file: {exc}") from exc
    value: JsonValue = read_json(text)
    if not isinstance(value, dict):
        raise TelemetryError(f"{path}: value is not a JSON object")
    return value


def _stat_token(path: Path) -> str:
    if not path.exists() and not path.is_symlink():
        return "missing"
    try:
        info = path.stat()
    except OSError as exc:
        raise TelemetryError(f"{path}: cannot stat run file: {exc}") from exc
    return f"{info.st_mtime_ns}:{info.st_size}"


def _lock_state(path: Path) -> str:
    if not path.exists() and not path.is_symlink():
        return "missing"
    return "held" if lock_held(path) else "free"

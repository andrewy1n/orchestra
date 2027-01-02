"""A fake GitHub Actions service with a bare Git remote and a scripted gh."""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_RUN_PATH = re.compile(r"/actions/runs/(\d+)/(artifacts|jobs)")


def _git(
    *args: str, cwd: Path | None = None, check: bool = True
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=check,
    )


@contextmanager
def _state_lock() -> Generator[dict[str, object]]:
    path = Path(os.environ["FAKE_ACTIONS_STATE"])
    lock_path = path.with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            state: dict[str, object] = (
                json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            )
            yield state
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(state), encoding="utf-8")
            temporary.replace(path)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _error(message: str) -> int:
    sys.stderr.write(message + "\n")
    return 1


def _worker_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("CI", None)
    env.pop("ORCHESTRA_PINNED_CODE", None)
    return env


def _pids() -> dict[int, list[int]]:
    children: dict[int, list[int]] = {}
    proc = Path("/proc")
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            stat = (entry / "stat").read_text(encoding="utf-8")
        except OSError:
            continue
        close = stat.rfind(")")
        fields = stat[close + 2 :].split() if close >= 0 else []
        if len(fields) < 2:
            continue
        try:
            parent = int(fields[1])
        except ValueError:
            continue
        children.setdefault(parent, []).append(pid)
    return children


def _kill_tree(pid: int) -> None:
    tree = _pids()
    pending = [pid]
    found: list[int] = []
    while pending:
        current = pending.pop()
        found.append(current)
        pending.extend(tree.get(current, ()))
    for item in reversed(found):
        try:
            os.kill(item, signal.SIGKILL)
        except OSError:
            continue


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _refresh_run(run: dict[str, object]) -> None:
    if run.get("status") == "completed":
        return
    raw_jobs = run.get("jobs")
    if not isinstance(raw_jobs, list):
        return
    running = False
    for job in raw_jobs:
        if not isinstance(job, dict) or job.get("status") == "completed":
            continue
        pid = job.get("pid")
        if isinstance(pid, int) and _pid_alive(pid):
            running = True
            continue
        result_path = job.get("result_path")
        conclusion = "failure"
        if isinstance(result_path, str) and Path(result_path).is_file():
            try:
                raw = json.loads(Path(result_path).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                raw = None
            if isinstance(raw, dict) and not raw.get("error") and raw.get("cancelled") is not True:
                conclusion = "success"
        job["status"] = "completed"
        job["conclusion"] = conclusion
    if not running and all(
        isinstance(job, dict) and job.get("status") == "completed" for job in raw_jobs
    ):
        run["status"] = "completed"
        failed = any(
            isinstance(job, dict) and job.get("conclusion") != "success" for job in raw_jobs
        )
        run["conclusion"] = "failure" if failed else "success"


def _dispatch(state: dict[str, object], args: list[str]) -> int:
    ref: str | None = None
    inputs: dict[str, str] = {}
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--ref" and index + 1 < len(args):
            ref = args[index + 1]
            index += 2
        elif token in ("-f", "--field") and index + 1 < len(args):
            key, _, value = args[index + 1].partition("=")
            inputs[key] = value
            index += 2
        elif token in ("-R", "--repo") and index + 1 < len(args):
            index += 2
        else:
            index += 1
    faults = state.get("faults", {})
    if isinstance(faults, dict) and faults.get("dispatch"):
        return _error("dispatch failed")
    if ref is None:
        return _error("workflow run needs --ref")
    remote = Path(str(state["remote"]))
    resolved = _git("--git-dir", str(remote), "rev-parse", f"refs/heads/{ref}", check=False)
    if resolved.returncode != 0:
        return _error(f"branch not found: {ref}")
    sha = resolved.stdout.strip()
    message = _git("--git-dir", str(remote), "log", "-1", "--format=%B", sha, check=False)
    if message.returncode != 0:
        return _error("cannot read branch commit")
    try:
        payload = json.loads(message.stdout)
    except json.JSONDecodeError as error:
        return _error(f"invalid request commit: {error}")
    raw_groups = payload.get("groups") if isinstance(payload, dict) else payload
    if not isinstance(raw_groups, list):
        return _error("request commit has no groups")
    raw_numbers = inputs.get("groups", "[]")
    try:
        numbers = json.loads(raw_numbers)
    except json.JSONDecodeError as error:
        return _error(f"invalid groups input: {error}")
    if not isinstance(numbers, list):
        return _error("invalid groups input")
    raw_next = state.get("next_run", 1)
    number = raw_next if type(raw_next) is int else 1
    state["next_run"] = number + 1
    run_dir = Path(str(state["state_dir"])) / f"run-{number}"
    run_dir.mkdir(parents=True, exist_ok=True)
    jobs: list[dict[str, object]] = []
    job_fault = isinstance(faults, dict) and bool(faults.get("job_fail"))
    asynchronous = bool(state.get("async")) or (
        isinstance(faults, dict) and bool(faults.get("async"))
    )
    for value in numbers:
        if not isinstance(value, int) or value < 0 or value >= len(raw_groups):
            continue
        parts = raw_groups[value]
        if not isinstance(parts, list):
            return _error("request group is not a list")
        if job_fault:
            jobs.append(
                {
                    "name": f"group-{value}",
                    "status": "completed",
                    "conclusion": "failure",
                    "result_path": "",
                }
            )
            continue
        clone = run_dir / f"work-{value}"
        cloned = _git("clone", "-q", str(remote), str(clone), check=False)
        if cloned.returncode != 0:
            return _error(f"cannot clone remote: {cloned.stderr.strip()}")
        checked = _git("-C", str(clone), "checkout", "-q", "--detach", sha, check=False)
        if checked.returncode != 0:
            return _error(f"cannot check out branch: {checked.stderr.strip()}")
        parent = _git("-C", str(clone), "rev-parse", f"{sha}^", check=True).stdout.strip()
        moved = _git("-C", str(clone), "checkout", "-q", "--detach", parent, check=False)
        if moved.returncode != 0:
            return _error(f"cannot move to task commit: {moved.stderr.strip()}")
        request_dir = run_dir / f"request-{value}"
        request_dir.mkdir(parents=True, exist_ok=True)
        request = {
            "root": str(clone),
            "groups": parts,
            "live_output": None,
            "continue_after_failure": True,
        }
        (request_dir / "request.json").write_text(
            json.dumps(request, sort_keys=True), encoding="utf-8"
        )
        command = [
            sys.executable,
            "-m",
            "orchestra.conductor.verification.runners.local_worker",
            str(request_dir),
        ]
        result_path = request_dir / "result.json"
        job: dict[str, object] = {
            "name": f"group-{value}",
            "status": "completed",
            "conclusion": "success",
            "result_path": str(result_path),
        }
        if asynchronous:
            process = subprocess.Popen(
                command,
                cwd=clone,
                env=_worker_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            job["pid"] = process.pid
            job["status"] = "in_progress"
            job["conclusion"] = None
        else:
            completed = subprocess.run(
                command,
                cwd=clone,
                env=_worker_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if completed.returncode != 0:
                job["conclusion"] = "failure"
        jobs.append(job)
    failed = any(job["conclusion"] == "failure" for job in jobs)
    cancelled = isinstance(faults, dict) and bool(faults.get("cancelled_run"))
    run: dict[str, object] = {
        "number": number,
        "workflow": "remote-checks.yml",
        "branch": ref,
        "sha": sha,
        "status": "completed" if cancelled or (not asynchronous or failed) else "in_progress",
        "conclusion": "cancelled"
        if cancelled
        else (None if asynchronous and not failed else ("failure" if failed else "success")),
        "url": f"https://github.com/fake/repository/actions/runs/{number}",
        "jobs": jobs,
    }
    runs = state.setdefault("runs", {})
    if isinstance(runs, dict):
        runs[str(number)] = run
    if isinstance(faults, dict) and faults.get("dispatch_reply_lost"):
        return _error("dispatch reply lost")
    return 0


def _run_list(state: dict[str, object], args: list[str]) -> int:
    branch: str | None = None
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--branch" and index + 1 < len(args):
            branch = args[index + 1]
            index += 2
        elif token in ("--workflow", "--limit", "--json", "-R", "--repo") and index + 1 < len(args):
            index += 2
        else:
            index += 1
    faults = state.get("faults", {})
    if isinstance(faults, dict):
        remaining = faults.get("list_failures")
        if isinstance(remaining, int) and remaining > 0:
            faults["list_failures"] = remaining - 1
            return _error("run list request failed")
        if faults.get("list_fail"):
            return _error("run list request failed")
        hidden_lists = faults.get("hidden_lists")
        if isinstance(hidden_lists, int) and hidden_lists > 0:
            faults["hidden_lists"] = hidden_lists - 1
            sys.stdout.write("[]\n")
            return 0
        if faults.get("hide_run"):
            sys.stdout.write("[]\n")
            return 0
    queued = isinstance(faults, dict) and bool(faults.get("queued_run"))
    runs = state.get("runs", {})
    if not isinstance(runs, dict):
        return _error("missing runs")
    rows: list[dict[str, object]] = []
    for key in sorted(runs, key=lambda item: int(item), reverse=True):
        run = runs[key]
        if not isinstance(run, dict):
            continue
        _refresh_run(run)
        if branch is not None and run.get("branch") != branch:
            continue
        rows.append(
            {
                "databaseId": run.get("number"),
                "status": "queued" if queued else run.get("status"),
                "conclusion": None if queued else run.get("conclusion"),
                "url": run.get("url"),
            }
        )
    sys.stdout.write(json.dumps(rows) + "\n")
    return 0


def _api(state: dict[str, object], args: list[str]) -> int:
    if not args:
        return _error("api needs a path")
    match = _RUN_PATH.search(args[0])
    if match is None:
        return _error(f"unsupported api path: {args[0]}")
    number = int(match.group(1))
    kind = match.group(2)
    runs = state.get("runs", {})
    if not isinstance(runs, dict) or str(number) not in runs:
        return _error(f"run {number} does not exist")
    run = runs[str(number)]
    if not isinstance(run, dict):
        return _error("invalid run")
    _refresh_run(run)
    raw_jobs = run.get("jobs", [])
    if not isinstance(raw_jobs, list):
        return _error("invalid jobs")
    if kind == "jobs":
        rows = [
            {
                "name": job.get("name"),
                "status": job.get("status"),
                "conclusion": job.get("conclusion"),
            }
            for job in raw_jobs
            if isinstance(job, dict)
        ]
        sys.stdout.write(json.dumps({"total_count": len(rows), "jobs": rows}) + "\n")
        return 0
    faults = state.get("faults", {})
    hidden = faults.get("missing_artifact") if isinstance(faults, dict) else None
    rows = []
    for job in raw_jobs:
        if not isinstance(job, dict):
            continue
        name = job.get("name")
        result_path = job.get("result_path")
        if not isinstance(name, str) or not isinstance(result_path, str) or not result_path:
            continue
        if hidden is True:
            continue
        if isinstance(hidden, int) and name == f"group-{hidden}":
            continue
        if not Path(result_path).is_file():
            continue
        rows.append({"name": name.replace("group-", "result-"), "expired": False})
    sys.stdout.write(json.dumps({"total_count": len(rows), "artifacts": rows}) + "\n")
    return 0


def _run_download(state: dict[str, object], args: list[str]) -> int:
    number: int | None = None
    name: str | None = None
    directory: Path | None = None
    index = 0
    while index < len(args):
        token = args[index]
        if token.isdigit() and number is None:
            number = int(token)
            index += 1
        elif token == "--name" and index + 1 < len(args):
            name = args[index + 1]
            index += 2
        elif token == "--dir" and index + 1 < len(args):
            directory = Path(args[index + 1])
            index += 2
        elif token in ("-R", "--repo") and index + 1 < len(args):
            index += 2
        else:
            index += 1
    if number is None or name is None or directory is None:
        return _error("run download needs a run, --name and --dir")
    runs = state.get("runs", {})
    if not isinstance(runs, dict) or str(number) not in runs:
        return _error(f"run {number} does not exist")
    run = runs[str(number)]
    if not isinstance(run, dict):
        return _error("invalid run")
    raw_jobs = run.get("jobs", [])
    source: Path | None = None
    if isinstance(raw_jobs, list):
        for job in raw_jobs:
            if (
                isinstance(job, dict)
                and str(job.get("name", "")).replace("group-", "result-") == name
            ):
                path = job.get("result_path")
                if isinstance(path, str) and Path(path).is_file():
                    source = Path(path)
                break
    if source is None:
        return _error(f"artifact {name} is missing")
    directory.mkdir(parents=True, exist_ok=True)
    slow = state.get("faults", {})
    delay = slow.get("download_seconds") if isinstance(slow, dict) else None
    if isinstance(delay, (int, float)):
        time.sleep(delay)
    text = source.read_text(encoding="utf-8")
    faults = state.get("faults", {})
    if isinstance(faults, dict) and faults.get("incomplete_result"):
        try:
            raw = json.loads(text)
        except json.JSONDecodeError:
            raw = {}
        if isinstance(raw, dict):
            raw.pop("groups", None)
            text = json.dumps(raw)
    if isinstance(faults, dict) and faults.get("signal_exit"):
        try:
            raw = json.loads(text)
        except json.JSONDecodeError:
            raw = {}
        if isinstance(raw, dict) and isinstance(raw.get("groups"), list):
            for group in raw["groups"]:
                if isinstance(group, dict):
                    group["exit_code"] = 137
            text = json.dumps(raw)
    (directory / "result.json").write_text(text, encoding="utf-8")
    return 0


def _run_cancel(state: dict[str, object], args: list[str]) -> int:
    number: int | None = None
    for token in args:
        if token.isdigit():
            number = int(token)
            break
    if number is None:
        return _error("run cancel needs a run number")
    runs = state.get("runs", {})
    if not isinstance(runs, dict) or str(number) not in runs:
        return _error(f"run {number} does not exist")
    run = runs[str(number)]
    if not isinstance(run, dict):
        return _error("invalid run")
    raw_jobs = run.get("jobs", [])
    if isinstance(raw_jobs, list):
        for job in raw_jobs:
            if not isinstance(job, dict):
                continue
            pid = job.get("pid")
            if isinstance(pid, int):
                _kill_tree(pid)
            job["status"] = "completed"
            job["conclusion"] = "cancelled"
    run["status"] = "completed"
    run["conclusion"] = "cancelled"
    return 0


def gh_main(argv: list[str]) -> int:
    if not argv or argv == ["--version"]:
        sys.stdout.write("gh version 2.65.0 (2027-01-01)\n")
        return 0
    with _state_lock() as state:
        if argv[:2] == ["workflow", "run"]:
            return _dispatch(state, argv[2:])
        if argv[:2] == ["run", "list"]:
            return _run_list(state, argv[2:])
        if argv[:2] == ["run", "download"]:
            return _run_download(state, argv[2:])
        if argv[:2] == ["run", "cancel"]:
            return _run_cancel(state, argv[2:])
        if argv[:1] == ["api"]:
            return _api(state, argv[1:])
    return _error(f"unsupported gh command: {' '.join(argv)}")


class FakeActions:
    """The fake remote, gh command and run store for one test."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.base.mkdir(parents=True, exist_ok=True)
        self.remote = base / "remote.git"
        self.bin = base / "bin"
        self.bin.mkdir(exist_ok=True)
        self.state_dir = base / "state"
        self.state_dir.mkdir(exist_ok=True)
        self.state_path = self.state_dir / "state.json"
        if not self.remote.exists():
            _git("init", "-q", "--bare", str(self.remote))
        if not self.state_path.exists():
            self.state_path.write_text(
                json.dumps(
                    {
                        "remote": str(self.remote),
                        "state_dir": str(self.state_dir),
                        "runs": {},
                        "next_run": 1,
                        "faults": {},
                    }
                ),
                encoding="utf-8",
            )
        script = self.bin / "gh"
        script.write_text(
            f"#!{sys.executable}\n"
            "import sys\n"
            f"sys.path.insert(0, {str(REPO_ROOT)!r})\n"
            "from tests.conductor.fake_actions import gh_main\n"
            "raise SystemExit(gh_main(sys.argv[1:]))\n",
            encoding="utf-8",
        )
        script.chmod(0o755)

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PATH", f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}")
        monkeypatch.setenv("FAKE_ACTIONS_STATE", str(self.state_path))

    def set_fault(self, key: str, value: object) -> None:
        with _state_lock() as state:
            faults = state.setdefault("faults", {})
            if isinstance(faults, dict):
                faults[key] = value

    def clear_fault(self, key: str) -> None:
        with _state_lock() as state:
            faults = state.get("faults")
            if isinstance(faults, dict):
                faults.pop(key, None)

    def set_async(self, value: bool) -> None:
        with _state_lock() as state:
            state["async"] = value

    def runs(self) -> dict[str, object]:
        with _state_lock() as state:
            runs = state.get("runs", {})
            return dict(runs) if isinstance(runs, dict) else {}

    def init_repo(
        self,
        root: Path,
        *,
        branch: str = "main",
        files: dict[str, str] | None = None,
    ) -> str:
        root.mkdir(parents=True, exist_ok=True)
        for name, content in (files or {}).items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        if not (root / ".git").exists():
            _git("init", "-q", cwd=root)
        _git("config", "user.email", "test@example.com", cwd=root)
        _git("config", "user.name", "test", cwd=root)
        _git("symbolic-ref", "HEAD", f"refs/heads/{branch}", cwd=root)
        _git("add", "-A", cwd=root)
        _git("commit", "-q", "--allow-empty", "-m", "task", cwd=root)
        remotes = _git("remote", cwd=root).stdout.split()
        if "origin" not in remotes:
            _git("remote", "add", "origin", str(self.remote), cwd=root)
        _git("push", "-q", "--force", "origin", f"HEAD:refs/heads/{branch}", cwd=root)
        head = _git("rev-parse", "HEAD", cwd=root).stdout.strip()
        _git("update-ref", f"refs/remotes/origin/{branch}", head, cwd=root)
        return head

    def remote_branches(self) -> tuple[str, ...]:
        listing = _git(
            "--git-dir",
            str(self.remote),
            "for-each-ref",
            "--format=%(refname:short)",
            "refs/heads",
        ).stdout
        return tuple(line for line in listing.splitlines() if line)

    def remote_branch_tip(self, branch: str) -> str | None:
        result = _git(
            "--git-dir", str(self.remote), "rev-parse", f"refs/heads/{branch}", check=False
        )
        return result.stdout.strip() if result.returncode == 0 else None

    def create_remote_branch(self, branch: str, commit: str) -> None:
        _git("--git-dir", str(self.remote), "update-ref", f"refs/heads/{branch}", commit)

    def copy_output(self, path: Path, dest: Path) -> None:
        shutil.copyfile(path, dest)

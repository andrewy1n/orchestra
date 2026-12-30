"""A fake job runner and a ready `Run` for the deliver loop tests."""

from __future__ import annotations

import io
import re
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from deliver_support import PHASE

from orchestra.canon.project import Project
from orchestra.conductor.agents import AgentJob, AgentResult, ErrorKind, JobRole
from orchestra.conductor.agents.ledger import Ledger, ledger_path
from orchestra.conductor.agents.telemetry import RunFlags
from orchestra.config.project_config import load_project_config
from orchestra.stage.deliver import preflight
from orchestra.stage.deliver.context import Run
from orchestra.stage.deliver.progress import Progress
from orchestra.stage.deliver.routing import NO_FLAGS, Router, RunnerFlags
from orchestra.views.cli import architecture_context, render_brief

CLEAN_CHECK = """
[checks.clean]
kind = "static"
command = "test ! -e BROKEN"

[levels.task]
trigger = "task-close"
budget = 60
checks = ["clean"]
"""

_SINGLE = re.compile(r"# (?:Build task|Fix task|Repair lane) `([^`]+)`\n\nWork only in `([^`]+)`")
_BATCH = re.compile(r"# Task `([^`]+)`\n\nwrite_root: `([^`]+)`")

PHASE_CHECKS = """
[deliver]
poll_interval_s = 1

[checks.clean]
kind = "static"
command = "test ! -e BROKEN"

[checks.review]
kind = "review"
plugin = "review"
gate = "block"

[levels.phase]
trigger = "phase-verify"
budget = 120
checks = ["clean", "review"]
"""

_INTEGRATION = (
    "integration:\n  interfaces: a\n  assumptions: b\n  invariants: c\n  conflicts: none\n"
)
REVIEW_PASS = f"verdict: PASS\nfindings: []\n{_INTEGRATION}"


def needs_work(severity: str = "blocker") -> str:
    return (
        "verdict: NEEDS_WORK\nfindings:\n"
        "  - task: a\n    kind: behavior-bug\n    expected: a greets\n"
        f"    observed: a is silent\n    severity: {severity}\n    blocking: true\n"
        "    requirement: R1\n    trigger: any run\n    consequence: no greeting\n"
        "    locations: a.py:1\n"
        f"{_INTEGRATION}"
    )


_LISTED_IMAGE = re.compile(r"`(\.suite/capture-(?:head|base)/[^`]+\.png)`")


def listed_images(prompt: str) -> list[str]:
    return list(dict.fromkeys(_LISTED_IMAGE.findall(prompt)))


def succeeded(
    text: str, tokens: int | None = None, opened_paths: Sequence[str] | None = None
) -> AgentResult:
    return AgentResult(
        "ok", "none", text, "fake", tokens_total=tokens, opened_paths=list(opened_paths or ())
    )


def failed(text: str, kind: ErrorKind = "crash") -> AgentResult:
    return AgentResult("error", kind, text, "fake")


@dataclass(frozen=True)
class Call:
    role: JobRole
    tasks: dict[str, Path]
    cwd: Path
    prompt: str
    extra_dirs: tuple[Path, ...]
    model: str | None
    sandbox: bool = False


def write_tasks(call: Call) -> None:
    for task, root in call.tasks.items():
        (root / f"{task}.txt").write_text(f"{task}\n")


Behaviour = Callable[[Call], "str | AgentResult | None"]


@dataclass
class FakeRunner:
    behave: Behaviour = write_tasks
    calls: list[Call] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def run(self, job: AgentJob) -> AgentResult:
        prompt = job.prompt_file.read_text()
        found = _SINGLE.findall(prompt) or _BATCH.findall(prompt)
        call = Call(
            job.role,
            {task: Path(root) for task, root in found},
            job.cwd,
            prompt,
            job.extra_dirs,
            job.model,
            job.sandbox,
        )
        with self._lock:
            self.calls.append(call)
        answer = self.behave(call)
        if isinstance(answer, AgentResult):
            return answer
        opened = listed_images(prompt) if job.role == "review" else []
        return succeeded(answer or "done", tokens=10, opened_paths=opened)

    def roles(self) -> list[JobRole]:
        return [call.role for call in self.calls]


@dataclass
class FakeClock:
    now: float = 1000.0
    sleeps: list[float] = field(default_factory=list)

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def start_run(
    project: Project,
    repo: Path,
    runner: FakeRunner,
    stream: io.StringIO | None = None,
    clock: FakeClock | None = None,
    flags: RunnerFlags = NO_FLAGS,
) -> Run:
    ready = preflight.prepare(project, repo, PHASE, flags)
    log = repo / ".git" / "orchestra" / "deliver" / PHASE
    clock = clock or FakeClock()
    ledger = Ledger(ledger_path(ready.place.repo), clock.time)
    progress = Progress(log, stream or io.StringIO(), repo=ready.place.repo, phase=PHASE)
    progress.open_run(RunFlags(prefer=flags.prefer, exclude=flags.exclude, runner=flags.runner))
    return Run(
        project,
        ready,
        Router(
            ready.agents,
            ledger,
            lambda spec: runner,
            clock.time,
            sleep=clock.sleep,
            flags=flags,
            progress=progress,
        ),
        load_project_config(ready.place.worktree).deliver,
        progress,
        render_brief,
        architecture_context,
    )

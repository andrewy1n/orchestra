"""What every adapter that runs an agent CLI shares."""

from __future__ import annotations

import os
import time
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from typing import ClassVar, TypeGuard

from orchestra.canon.job import JOB_ENV
from orchestra.conductor.agents.errors import classify
from orchestra.conductor.agents.types import AgentJob, AgentResult, ErrorKind, Status
from orchestra.tools.cli_tool import CliTool

_DETAIL_LIMIT = 2000


def is_object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def is_array(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


@dataclass(frozen=True)
class Reply:
    """What the CLI output says about the job."""

    final_text: str
    failed: bool
    tokens_total: int | None = None
    cost_usd: float | None = None


class CliAdapter(ABC):
    name: ClassVar[str]
    cli: ClassVar[type[CliTool]]

    @abstractmethod
    def arguments(self, job: AgentJob, prompt: str) -> list[str]: ...

    @abstractmethod
    def read(self, stdout: str) -> Reply | None:
        """Return None when the output holds no readable result."""

    def environment(self) -> Mapping[str, str]:
        return {**os.environ, JOB_ENV: "1"}

    def stdin(self, prompt: str) -> str:
        return prompt

    def run(self, job: AgentJob) -> AgentResult:
        cli = self.cli(job.cwd, timeout=job.timeout_s, env=self.environment())
        prompt = job.prompt_file.read_text(encoding="utf-8")
        started = time.monotonic()
        done = cli.attempt(self.arguments(job, prompt), self.stdin(prompt))
        code, stdout, stderr = done.returncode, done.stdout, done.stderr
        if done.timed_out:
            self._keep(job, stdout, stderr)
            reply = Reply(f"{cli.executable} timed out after {job.timeout_s}s", True)
            return self._result(job, started, "timeout", "crash", reply)
        if code is None:
            return self._result(job, started, "error", "crash", Reply(stderr, True))
        self._keep(job, stdout, stderr)
        reply = self.read(stdout)
        if reply is not None and reply.failed:
            kind = classify(reply.final_text, "none")
            return self._result(job, started, "error", kind, reply)
        if reply is not None and code == 0:
            return self._result(job, started, "ok", "none", reply)
        detail = (stderr or stdout).strip()[-_DETAIL_LIMIT:]
        message = f"{cli.executable} exited with code {code} and no result: {detail}"
        if reply is not None:
            message = f"{cli.executable} exited with code {code}: {detail}"
        kind = classify(detail, "output" if code == 0 else "crash")
        failed = Reply(
            message,
            True,
            reply.tokens_total if reply else None,
            reply.cost_usd if reply else None,
        )
        return self._result(job, started, "error", kind, failed)

    def _keep(self, job: AgentJob, stdout: str, stderr: str) -> None:
        job.transcript_file.write_text(stdout + stderr, encoding="utf-8")

    def _result(
        self,
        job: AgentJob,
        started: float,
        status: Status,
        error_kind: ErrorKind,
        reply: Reply,
    ) -> AgentResult:
        return AgentResult(
            status=status,
            error_kind=error_kind,
            final_text=reply.final_text,
            runner=self.name,
            model=job.model,
            tokens_total=reply.tokens_total,
            cost_usd=reply.cost_usd,
            duration_s=time.monotonic() - started,
            transcript=job.transcript_file if job.transcript_file.is_file() else None,
        )

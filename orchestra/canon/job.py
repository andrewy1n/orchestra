"""The agent job marker and the store write refusal it causes."""

from __future__ import annotations

import os
from pathlib import Path

from orchestra.canon.errors import JobWriteError

JOB_ENV = "ORCHESTRA_JOB"


def inside_job() -> bool:
    return os.environ.get(JOB_ENV) == "1"


def refuse_job_write(store: Path) -> None:
    if inside_job():
        raise JobWriteError(f"store writes are refused inside an agent job ({JOB_ENV}=1): {store}")

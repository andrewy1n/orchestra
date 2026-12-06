from __future__ import annotations

from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.score.planning.phase import Phase


def gated_task_plan_review(
    project: Project, records: list[Record], phase: Phase, token: str
) -> tuple[JsonObject, ...]:
    del project, records, phase, token
    return ()

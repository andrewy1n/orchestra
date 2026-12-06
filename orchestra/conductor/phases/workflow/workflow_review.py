from __future__ import annotations

from collections.abc import Sequence

from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.score.workflow.workflow_reviews import Authority, Step, WorkflowReviewError


def record_step_review(
    project: Project,
    *,
    phase: str,
    step: Step,
    artifact: Record,
    authority: Authority | None,
    basis: str | None,
    source_reviews: Sequence[Record] = (),
) -> Record:
    del project
    raise WorkflowReviewError(
        "score:step-review is retired"
        f" (phase {phase}, step {step}, artifact {artifact['id']},"
        f" authority {authority}, basis {basis!r}, sources {len(list(source_reviews))})"
    )

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple

from orchestra.canon.types import Record
from orchestra.score.planning.work_item import read_work_item

SIZE_BANDS: dict[str, tuple[int, int]] = {
    "XS": (1, 2),
    "S": (2, 5),
    "M": (5, 10),
    "L": (10, 20),
    "XL": (20, 40),
}


class ShapeWarning(NamedTuple):
    code: str
    subject: str
    message: str


def plan_shape_warnings(items: Sequence[Record]) -> list[ShapeWarning]:
    warnings: list[ShapeWarning] = []
    for item in items:
        if item["lifecycle_state"] != "planned":
            continue
        task = read_work_item(item)
        subject, size, estimate = task.subject, task.size, task.estimate_minutes
        if size is not None and size in SIZE_BANDS and estimate is not None:
            low, high = SIZE_BANDS[size]
            if not low <= estimate <= high:
                warnings.append(
                    ShapeWarning(
                        "estimate-outside-size-band",
                        subject,
                        f"estimate_minutes {estimate} is outside the {size} band {low}-{high}",
                    )
                )
    return warnings

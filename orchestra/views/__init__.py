"""Entry points for derived views."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from orchestra.canon.project import Project
    from orchestra.canon.types import Record


def render_brief(
    subject: str,
    records: list[Record],
    *,
    root: Path | None = None,
    project: Project | None = None,
) -> str:
    from orchestra.views.render import render_brief as render

    return render(subject, records, root=root, project=project)

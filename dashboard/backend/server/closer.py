"""Close merged phases without an agent session."""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from orchestra.canon.project import Project
from orchestra.canon.registry import STORE_FAILURES, registered_projects
from orchestra.conductor.landing.github_pr import github_client
from orchestra.conductor.phases.progress import close
from orchestra.tools.errors import OrchestraError
from orchestra.tools.git import Git

SWEEP_SECONDS = 60.0


def _report(line: str) -> None:
    print(f"dashboard: {line}", file=sys.stderr)


class MergedPhaseCloser:
    def __init__(
        self,
        launch: Project,
        *,
        states_for: Callable[[Path], close.PullRequestStates] = github_client,
        report: Callable[[str], None] = _report,
    ) -> None:
        self._launch = launch
        self._states_for = states_for
        self._report = report
        self._reported: set[str] = set()

    def start(self) -> None:
        threading.Thread(target=self._sweep_forever, name="close-merged", daemon=True).start()

    def _sweep_forever(self) -> None:
        while True:
            self.sweep()
            time.sleep(SWEEP_SECONDS)

    def sweep(self) -> None:
        lines: list[str] = []
        seen = {self._launch.project_root}
        lines.extend(self._sweep_project(self._launch))
        try:
            entries = registered_projects()
        except OrchestraError as error:
            entries = []
            lines.append(f"close sweep cannot read the project registry: {error}")
        for entry in entries:
            if entry.root in seen:
                continue
            seen.add(entry.root)
            try:
                lines.extend(self._sweep_project(entry.open()))
            except STORE_FAILURES as error:
                lines.append(f"close sweep cannot open {entry.root}: {error}")
        for line in lines:
            if line not in self._reported:
                self._report(line)
        self._reported = set(lines)

    def _sweep_project(self, project: Project) -> list[str]:
        root = project.project_root
        try:
            project.sync()
            phases = close.unclosed_phases(project)
            if not phases:
                return []
            repo = Git(root).primary_checkout()
            results = close.close_all(project, repo, self._states_for(repo), phases=phases)
        except (*STORE_FAILURES, OrchestraError, RuntimeError, ValueError) as error:
            return [f"close sweep failed for {root}: {error}"]
        lines: list[str] = []
        for item in results:
            if isinstance(item, str):
                lines.append(f"close sweep failed for {root}: {item}")
            elif item.actions:
                lines.append(f"closed phase {item.phase}: pull request {item.number} merged")
            elif item.refusals:
                lines.append(f"close refused for {item.phase}: " + "; ".join(item.refusals))
        return lines

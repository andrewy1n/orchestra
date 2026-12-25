from __future__ import annotations

import io
from pathlib import Path

import pytest
from deliver_support import PHASE, make_world

from orchestra.canon.workspace import Workspace
from orchestra.stage.deliver import deliver
from orchestra.stage.deliver.context import JobFailed
from orchestra.views.cli import architecture_context, render_brief

_ADAPTER = """
from orchestra.conductor.agents import AgentResult


class Adapter:
    def run(self, job):
        return AgentResult("error", "auth", f"{job.role} by {job.model}", "other")
"""


def _install_adapter(root: Path) -> None:
    (root / "other_agent.py").write_text(_ADAPTER)
    info = root / "other_agent-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: other-agent\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text(
        "[orchestra.conductor.agent]\nother = other_agent:Adapter\n"
        "[orchestra.plugin_api]\nv2 = orchestra.canon.extensions:PLUGIN_API_VERSION\n"
        '[orchestra.plugin_config]\nother = {"type": "object"}\n'
    )


def test_a_run_sends_its_jobs_to_the_configured_adapter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    _install_adapter(plugins)
    monkeypatch.syspath_prepend(str(plugins))
    _, repo = make_world(tmp_path, config='\n[deliver]\nadapter = "other"\nmodel = "m"\n')

    with pytest.raises(JobFailed, match="error kind auth: build by m"):
        deliver(
            Workspace.resolve(repo),
            repo,
            PHASE,
            stream=io.StringIO(),
            render_brief=render_brief,
            architecture_context=architecture_context,
            cwd=repo,
        )

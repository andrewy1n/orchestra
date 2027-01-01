from __future__ import annotations

import json
from pathlib import Path

from deliver_run_support import FakeRunner, start_run
from deliver_support import PHASE, make_world

from orchestra.conductor.agents.ledger import Ledger, ledger_path
from orchestra.stage.deliver.build_loop import build

CONFIG = """
[deliver]
sandbox = "off"

[agents]
enabled_providers = ["codex"]
tier_order = ["light"]

[agents.tiers.light]
models = ["codex:gpt-5"]
policy = "preference"

[agents.sizes]
XS = "light"
S = "light"
M = "light"
L = "light"
XL = "light"

[agents.roles]
repair = "light"
review = "light"
"""


def test_generated_runner_name_reaches_the_job_ledger_and_routing_records(
    tmp_path: Path,
) -> None:
    project, repo = make_world(tmp_path, items={"a": ()}, config=CONFIG)
    runner = FakeRunner()
    run = start_run(project, repo, runner)

    assert build(run) is None

    jobs = [
        json.loads(line)
        for line in (repo / ".git" / "orchestra" / "deliver" / PHASE / "jobs.jsonl")
        .read_text()
        .splitlines()
    ]
    ended = [row for row in jobs if row.get("event") == "end"]
    assert ended
    assert {row["runner"] for row in ended} == {"codex:gpt-5"}
    assert all(row["pool"] == ["codex:gpt-5"] for row in ended)
    ledger = Ledger(ledger_path(repo)).lines()
    assert {line.runner for line in ledger} == {"codex:gpt-5"}
    (report,) = project.list("conductor:execution-report")
    assert report["payload"]["runner"] == "codex:gpt-5"
    assert runner.calls[0].model == "gpt-5"

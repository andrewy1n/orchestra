from __future__ import annotations

import contextlib
import json
import os
import signal
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from canon_support import make_project
from test_levels_cli import BASE, _run

from orchestra.canon import extensions
from orchestra.canon import project_config as project_config_module
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject
from orchestra.conductor.verification.levels import job, run_trigger
from orchestra.conductor.verification.levels import runner as runner_module
from orchestra.conductor.verification.levels import worker as worker_module
from orchestra.conductor.verification.levels.calibration import known_calibration, phase_calibration
from orchestra.conductor.verification.levels.runner import CheckOutcome, run_single
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.tuner.meta.output import envelope
from orchestra.tuner.plugins.api import PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult, Verdict

Behaviour = Callable[[PluginContext], TechniqueResult]


class _StubPlugin:
    plugin_id = "stub"

    def __init__(
        self, behaviour: Behaviour, seen: list[PluginContext], requires_calibration: bool
    ) -> None:
        self._behaviour = behaviour
        self._seen = seen
        self.requires_calibration = requires_calibration

    def validate_config(self, config: object) -> None:
        del config

    def execution_definition(self, config: object) -> JsonObject:
        del config
        return {}

    def validate_result(self, result: TechniqueResult) -> None:
        del result

    def run(self, config: object, context: PluginContext) -> TechniqueResult:
        self._seen.append(context)
        return self._behaviour(context)


class _Registration:
    def __init__(
        self, behaviour: Behaviour, seen: list[PluginContext], requires_calibration: bool
    ) -> None:
        self._behaviour = behaviour
        self._seen = seen
        self._requires = requires_calibration

    def load(self) -> Callable[[], _StubPlugin]:
        return lambda: _StubPlugin(self._behaviour, self._seen, self._requires)


def _install(
    monkeypatch: pytest.MonkeyPatch, behaviour: Behaviour, *, requires_calibration: bool = False
) -> list[PluginContext]:
    seen: list[PluginContext] = []

    def resolve(scope: str, plugin_id: str, *, key: str = "") -> _Registration:
        if plugin_id != "stub":
            raise extensions.PluginCatalogError(f"unknown {scope} plugin: {plugin_id}")
        return _Registration(behaviour, seen, requires_calibration)

    monkeypatch.setattr(runner_module, "resolve_plugin", resolve)
    monkeypatch.setattr(project_config_module, "resolve_plugin", resolve)
    return seen


def _verdict(verdict: Verdict, summary: str = "done") -> Behaviour:
    def behave(context: PluginContext) -> TechniqueResult:
        output = envelope("stub", context, summary, {"hits": ["a.py:1", "b.py:2"]})
        return TechniqueResult(verdict=verdict, output=output)

    return behave


def _catalog(
    root: Path, *, timeout: int = 60, gate: str = "block", trigger: str = "phase-verify"
) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "orchestra.toml").write_text(
        BASE
        + f'[checks.meta]\nkind = "static"\nplugin = "stub"\ntimeout = {timeout}\n'
        + f'gate = "{gate}"\n\n'
        + f'[levels.phase]\ntrigger = "{trigger}"\nbudget = 60\nchecks = ["meta"]\n',
        encoding="utf-8",
    )


def _only(outcomes: tuple[CheckOutcome, ...]) -> CheckOutcome:
    assert len(outcomes) == 1
    return outcomes[0]


def test_plugin_check_runs_in_process_with_calibrated_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _install(monkeypatch, _verdict("pass"))
    _catalog(tmp_path)
    run = run_trigger(
        tmp_path,
        "phase-verify",
        "rev9",
        base="origin/main",
        kind="repair",
        domain="guard-security",
    )
    assert _only(run.outcomes).status == "pass"
    (context,) = seen
    assert (context.kind, context.domain) == ("repair", "guard-security")
    assert (context.base_revision, context.phase_head, context.revision) == (
        "origin/main",
        "rev9",
        "rev9",
    )
    assert context.root == tmp_path


def test_plugin_check_without_kind_and_domain_fails_without_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _install(monkeypatch, _verdict("pass"), requires_calibration=True)
    _catalog(tmp_path)
    run = run_trigger(tmp_path, "phase-verify", "rev9", base="main")
    outcome = _only(run.outcomes)
    assert outcome.status == "fail"
    assert "--phase" in outcome.reason
    assert seen == []


def test_plugin_check_that_needs_no_calibration_runs_on_task_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _install(monkeypatch, _verdict("pass"))
    _catalog(tmp_path, trigger="task-close")
    run = run_trigger(tmp_path, "task-close", "rev9", base="main", changed_paths=["a.py"])
    assert _only(run.outcomes).status == "pass"
    assert [(c.kind, c.domain) for c in seen] == [(None, None)]


def test_task_close_passes_the_phase_calibration_to_plugin_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _install(monkeypatch, _verdict("pass"), requires_calibration=True)
    _catalog(tmp_path, trigger="task-close")
    run = run_trigger(
        tmp_path,
        "task-close",
        "rev9",
        base="main",
        changed_paths=["a.py"],
        kind="repair",
        domain="guard-security",
    )
    assert _only(run.outcomes).status == "pass"
    assert [(c.kind, c.domain) for c in seen] == [("repair", "guard-security")]


def test_run_single_fails_a_plugin_check_that_needs_calibration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _install(monkeypatch, _verdict("pass"), requires_calibration=True)
    _catalog(tmp_path)
    outcome = run_single(tmp_path, "meta")
    assert outcome.status == "fail"
    assert "needs the phase kind and domain" in outcome.reason
    assert seen == []


@pytest.mark.parametrize(
    ("verdict", "status"),
    [("pass", "pass"), ("fail", "fail"), ("skip", "skip"), ("error", "fail")],
)
def test_plugin_verdict_maps_to_check_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, verdict: Verdict, status: str
) -> None:
    _install(monkeypatch, _verdict(verdict, "why"))
    _catalog(tmp_path)
    outcome = _only(
        run_trigger(
            tmp_path, "phase-verify", "rev9", base="main", kind="deliver", domain="general"
        ).outcomes
    )
    assert outcome.status == status
    assert "why" in outcome.reason
    assert outcome.timed_out is False


def test_plugin_body_is_the_structured_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(monkeypatch, _verdict("fail", "two hits"))
    _catalog(tmp_path)
    outcome = _only(
        run_trigger(
            tmp_path, "phase-verify", "rev9", base="main", kind="repair", domain="general"
        ).outcomes
    )
    body = json.loads(outcome.output_tail)
    assert body["summary"] == "two hits"
    assert body["hits"] == ["a.py:1", "b.py:2"]
    assert (body["kind"], body["base"], body["head"]) == ("repair", "main", "rev9")


def test_failing_surface_plugin_check_does_not_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(monkeypatch, _verdict("fail"))
    _catalog(tmp_path, gate="advise")
    run = run_trigger(
        tmp_path, "phase-verify", "rev9", base="main", kind="deliver", domain="general"
    )
    assert _only(run.outcomes).status == "fail"
    assert not run.blocked


def test_plugin_exception_fails_the_check_with_its_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(context: PluginContext) -> TechniqueResult:
        raise ValueError("diff unreadable")

    _install(monkeypatch, explode)
    _catalog(tmp_path)
    run = run_trigger(
        tmp_path, "phase-verify", "rev9", base="main", kind="deliver", domain="general"
    )
    outcome = _only(run.outcomes)
    assert outcome.status == "fail"
    assert "ValueError: diff unreadable" in outcome.reason
    assert run.blocked


def test_plugin_that_swallows_exceptions_still_times_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def slow(context: PluginContext) -> TechniqueResult:
        with contextlib.suppress(Exception):
            time.sleep(30)
        return _verdict("pass")(context)

    _install(monkeypatch, slow)
    _catalog(tmp_path, timeout=1)
    outcome = _only(
        run_trigger(
            tmp_path, "phase-verify", "rev9", base="main", kind="deliver", domain="general"
        ).outcomes
    )
    assert outcome.status == "timeout"
    assert outcome.timed_out is True
    assert "exceeded 1s" in outcome.reason


def test_input_kind_plugin_check_keeps_awaiting_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _install(monkeypatch, _verdict("pass"))
    _catalog(tmp_path)
    config = (tmp_path / "orchestra.toml").read_text(encoding="utf-8")
    (tmp_path / "orchestra.toml").write_text(
        config.replace('kind = "static"', 'kind = "review"'), encoding="utf-8"
    )
    outcome = _only(
        run_trigger(
            tmp_path, "phase-verify", "rev9", base="main", kind="deliver", domain="general"
        ).outcomes
    )
    assert outcome.status == "awaiting-input"
    assert seen == []


def _seed_phase(project: Project, *, kind: str, domain: str) -> None:
    effort: JsonObject = {"goal": "Fix it", "kind": kind}
    project.create(record_type="score:effort", subject="e1", payload=effort)
    phase: JsonObject = {"title": "Phase", "ordinal": 1, "effort": "e1"}
    project.create(
        record_type="score:phase",
        subject="p1",
        payload=phase,
        body="## Problem\n\nP.\n\n## Approach\n\nA.\n\n## Exit criteria\n\nE.\n",
    )
    contract = "- **R1:** the requirement"
    blueprint: JsonObject = {
        "phase": "p1",
        "effort": "e1",
        "domain": domain,
        "requirements": ["R1"],
        "template_version": 1,
        "contract_sha256": compute_contract_sha256(contract),
    }
    project.create(
        record_type="score:blueprint",
        subject="bp-p1",
        payload=blueprint,
        body=f"## Contract\n\n{contract}\n\n## Implementation Plan\n\nDo it.\n",
    )


def test_levels_run_phase_resolves_effort_kind_and_blueprint_domain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("CANON_STORE", "ORCHESTRA_STORE"):
        monkeypatch.delenv(name, raising=False)
    project = make_project(tmp_path)
    _seed_phase(project, kind="repair", domain="guard-security")
    seen = _install(monkeypatch, _verdict("pass"))
    _catalog(tmp_path)
    code, doc, err = _run(
        [
            "levels",
            "run",
            "--cwd",
            str(tmp_path),
            "--trigger",
            "phase-verify",
            "--revision",
            "rev1",
            "--base",
            "main",
            "--phase",
            "p1",
        ],
        capsys,
    )
    assert code == 0, err
    assert doc["results"][0]["status"] == "pass"
    assert [(c.kind, c.domain, c.base_revision) for c in seen] == [
        ("repair", "guard-security", "main")
    ]


def _levels_run_phase(
    root: Path, capsys: pytest.CaptureFixture[str], phase: str
) -> tuple[int, dict, str]:
    return _run(
        [
            "levels",
            "run",
            "--cwd",
            str(root),
            "--trigger",
            "phase-verify",
            "--revision",
            "rev1",
            "--base",
            "main",
            "--phase",
            phase,
        ],
        capsys,
    )


def test_levels_run_refuses_an_unknown_phase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("CANON_STORE", "ORCHESTRA_STORE"):
        monkeypatch.delenv(name, raising=False)
    make_project(tmp_path)
    seen = _install(monkeypatch, _verdict("pass"))
    _catalog(tmp_path)
    code, _doc, err = _levels_run_phase(tmp_path, capsys, "nope")
    assert code != 0
    assert "nope" in err
    assert seen == []


def test_levels_run_fails_a_plugin_check_for_a_phase_without_a_blueprint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("CANON_STORE", "ORCHESTRA_STORE"):
        monkeypatch.delenv(name, raising=False)
    project = make_project(tmp_path)
    project.create(
        record_type="score:effort", subject="e1", payload={"goal": "G", "kind": "repair"}
    )
    project.create(
        record_type="score:phase",
        subject="p1",
        payload={"title": "Phase", "ordinal": 1, "effort": "e1"},
        body="## Problem\n\nP.\n\n## Approach\n\nA.\n\n## Exit criteria\n\nE.\n",
    )
    seen = _install(monkeypatch, _verdict("pass"), requires_calibration=True)
    _catalog(tmp_path)
    code, doc, _err = _levels_run_phase(tmp_path, capsys, "p1")
    assert code != 0
    result = doc["results"][0]
    assert isinstance(result, dict)
    assert result["status"] == "fail"
    assert "blueprint" in str(result["reason"])
    assert seen == []


def test_levels_collect_stores_the_plugin_output_as_the_check_run_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("CANON_STORE", "ORCHESTRA_STORE"):
        monkeypatch.delenv(name, raising=False)
    project = make_project(tmp_path)
    _seed_phase(project, kind="repair", domain="guard-security")
    _install(monkeypatch, _verdict("fail", "two hits"))
    _catalog(tmp_path, gate="advise")
    run_id = "a" * 32
    directory = tmp_path / ".suite" / "levels" / run_id
    directory.mkdir(parents=True)
    worker_module.write_json(
        directory / "request.json",
        {
            "run_id": run_id,
            "root": str(tmp_path),
            "trigger": "phase-verify",
            "revision": "rev1",
            "base": "main",
            "store": None,
            "kind": "repair",
            "domain": "guard-security",
        },
    )
    lifecycle = os.open(os.devnull, os.O_RDWR)
    handler = signal.getsignal(signal.SIGTERM)
    try:
        assert worker_module.run(directory, lifecycle) == 0
    finally:
        signal.signal(signal.SIGTERM, handler)
    assert job.poll(tmp_path, run_id)["reason"] == "completed"
    code, doc, err = _run(
        [
            "levels",
            "collect",
            "--cwd",
            str(tmp_path),
            "--run-id",
            run_id,
            "--phase",
            "p1",
            "--effort",
            "e1",
        ],
        capsys,
    )
    assert code == 0, err
    assert "body" not in doc["results"][0]
    (stored,) = project.list("tuner:check-run")
    body = json.loads(stored.get("body") or "")
    assert body["summary"] == "two hits"
    assert (body["kind"], body["domain"], body["base"], body["head"]) == (
        "repair",
        "guard-security",
        "main",
        "rev1",
    )
    assert stored["payload"]["result"] == "fail"


def test_levels_start_writes_kind_and_domain_to_the_request(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(
        BASE + '[checks.ok]\nkind = "static"\ncommand = "true"\n\n'
        '[levels.phase]\ntrigger = "phase-verify"\nbudget = 60\nchecks = ["ok"]\n',
        encoding="utf-8",
    )
    run_id = job.start(
        tmp_path, "phase-verify", "rev1", "main", kind="repair", domain="guard-security"
    )
    request = job.read_request(tmp_path, run_id)
    assert (request["kind"], request["domain"]) == ("repair", "guard-security")
    plain = job.read_request(tmp_path, job.start(tmp_path, "phase-verify", "rev1", "main"))
    assert (plain["kind"], plain["domain"]) == (None, None)


def test_phase_calibration_reads_effort_kind_and_blueprint_domain(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    _seed_phase(project, kind="repair", domain="guard-security")
    assert phase_calibration(project.records(), "p1") == ("repair", "guard-security")
    assert known_calibration(project.records(), "p1") == ("repair", "guard-security")


def test_phase_calibration_raises_for_an_unknown_phase_while_known_calibration_does_not(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path)
    with pytest.raises(ValueError, match="nope"):
        phase_calibration(project.records(), "nope")
    assert known_calibration(project.records(), "nope") == (None, None)


def test_a_plugin_check_runs_by_hand_with_the_phase_calibration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _install(monkeypatch, _verdict("pass"), requires_calibration=True)
    project = make_project(tmp_path)
    _seed_phase(project, kind="repair", domain="guard-security")
    _catalog(tmp_path)

    argv = ["levels", "run", "--cwd", str(tmp_path), "--check", "meta", "--phase", "p1"]
    code, doc, err = _run([*argv, "--revision", "rev9", "--base", "main"], capsys)

    assert (code, doc["ok"]) == (0, True), err
    (context,) = seen
    assert (context.kind, context.domain, context.phase) == ("repair", "guard-security", "p1")
    assert (context.base_revision, context.phase_head) == ("main", "rev9")
    assert project.list("tuner:check-run") == []

from __future__ import annotations

import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import traceback
from collections.abc import Callable, Iterable, Mapping
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from canon_support import create, make_project
from record_readers.plant import plant, succeed

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra.canon.backend import open_backend
from orchestra.canon.project import Project, open_store
from orchestra.canon.project_config import ProjectConfig
from orchestra.canon.revision import with_revision
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.cli import main
from orchestra.conductor.cli import close as close_cli
from orchestra.conductor.landing import merge_evidence
from orchestra.conductor.phases.workflow.workflow import preview_run
from orchestra.conductor.tasks import wave
from orchestra.conductor.tasks.task_landing import land_and_close
from orchestra.score.workflow.workflow_reviews import Step, step_input_fingerprint
from orchestra.views.read import store as view_store

WORK_ITEM = "score:work-item"
ACCEPTANCE = "score:acceptance"
CHECK_RUN = "tuner:check-run"
TYPES = (WORK_ITEM, ACCEPTANCE, CHECK_RUN)
EFFORT = "ef"
PHASE = "ph"
DONE_PHASE = "p0"
MANUAL_PHASE = "pm"
LANDED_PHASE = "pl"
INTACT = "intact"
BROKEN = "broken"
PHASE_BODY = (
    "## Problem\n\np\n\n## Approach\n\na\n\n## Exit criteria\n\ne\n\n"
    "## Landing\n\nbranch: phase/{slug}\nworktree: {root}/.worktrees/{slug}\nbase: main\n"
)
SPEC_BODY = (
    "## Requirements\n\nR1: It works.\nR2: It stays working.\n\n"
    "## Acceptance criteria\n\nR1 holds.\n\n## Constraints\n\nx\n\n"
    "## Non-goals\n\nx\n\n## Invariants\n\nx\n\n## Assumptions\n\nx"
)
ITEM_BODY = "## Description\n\nR1: It works.\n\n## Approach\n\nDo it."
CONFIG = """\
[land]
adapter = "none"

[merge_evidence]
adapter = "scripted"

[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[checks.noop]
kind = "dynamic"
command = "true"
gate = "block"

[checks.review]
kind = "review"
plugin = "review"
gate = "block"

[levels.phase]
trigger = "phase-verify"
budget = 60
checks = ["noop", "review"]
"""


def _work_item(phase: str, **extra: JsonValue) -> JsonObject:
    return {
        "title": "Task",
        "assignee": "",
        "effort": EFFORT,
        "phase": phase,
        "kind": "deliver",
        "executor": "inline",
        "requirements": ["R1"],
        **extra,
    }


def _acceptance(phase: str, method: str = "check") -> JsonObject:
    return {
        "requirement": "R1",
        "method": method,
        "phase": phase,
        "effort": EFFORT,
        "criterion": "R1 holds",
        "verify_command": "true",
    }


def _check_run(criterion: str, method: str = "check") -> JsonObject:
    return {
        "criterion_id": criterion,
        "revision": "abc123",
        "result": "pass",
        "effort": EFFORT,
        "method": method,
        "signed_by": "",
    }


REQUIRED = {
    WORK_ITEM: ("title", "assignee", "effort"),
    ACCEPTANCE: ("effort", "method", "verify_command"),
    CHECK_RUN: ("criterion_id", "revision", "result", "effort", "method", "signed_by"),
}


def _each(value: JsonValue, fields: str) -> tuple[tuple[str, JsonValue], ...]:
    return tuple((field, value) for field in fields.split())


WRONG: dict[str, tuple[tuple[str, JsonValue], ...]] = {
    WORK_ITEM: (
        *_each(5, "title assignee effort phase kind executor size write_root"),
        *_each(5, "dispatch_id dispatch_started_at"),
        *_each("a", "requirements touches decisions source_reviews depends_on"),
        *_each("1", "estimate_minutes attempts"),
        ("effort", ["ef"]),
        ("phase", ["ph"]),
        ("phase", None),
        ("requirements", ["R1", 5]),
    ),
    ACCEPTANCE: (
        *_each(5, "effort method verify_command phase requirement oracle_policy claim criterion"),
        *_each("a", "requirements test_ids oracle_hashes"),
        *_each("maybe", "method oracle_policy"),
        ("effort", ["ef"]),
        ("phase", ["ph"]),
        ("phase", None),
        ("requirements", [5]),
    ),
    CHECK_RUN: (
        *_each(5, "criterion_id revision result effort method signed_by requirement"),
        *_each(5, "evidence_kind output_sha256 runner diff_sha256 signed_note trigger check"),
        *_each(5, "execution_digest scope_digest signature reused_from skip_reason"),
        *_each("a", "exit_code duration_s failing_node_ids informed_by levels timed_out"),
        *_each("maybe", "result method"),
        ("effort", ["ef"]),
    ),
}


@dataclass(frozen=True)
class Case:
    record_type: str
    field: str
    value: JsonValue = None
    missing: bool = False

    @property
    def name(self) -> str:
        short = self.record_type.split(":")[1]
        change = "missing" if self.missing else json.dumps(self.value)
        return f"{short}-{self.field}-{change}"

    def apply(self, payload: JsonObject) -> JsonObject:
        if self.missing:
            return {key: value for key, value in payload.items() if key != self.field}
        return {**payload, self.field: self.value}


CASES: tuple[Case, ...] = tuple(
    case
    for record_type in TYPES
    for case in (
        *(Case(record_type, field, missing=True) for field in REQUIRED[record_type]),
        *(Case(record_type, field, value) for field, value in WRONG[record_type]),
    )
)


@dataclass(frozen=True)
class World:
    stage: str
    base: Path
    replaced: Mapping[str, str]
    broken: Mapping[str, str]
    live: Mapping[str, str]
    tasks: Mapping[str, str]
    run: str
    landed_head: str
    head: str = ""
    needs: str = ""
    backlog: str = ""

    @property
    def root(self) -> Path:
        return self.base / "repo"

    @property
    def project(self) -> Project:
        return open_store(self.root)

    def saved(self, variant: str) -> Path:
        return self.base.with_name(f"{self.stage}-{variant}")

    def save(self, variant: str) -> None:
        shutil.copytree(self.base, self.saved(variant), symlinks=True)

    def restore(self, variant: str = INTACT) -> None:
        if variant == BROKEN and not self.saved(BROKEN).exists():
            self.restore()
            _rewrite(self, ((self.broken[case.name], case) for case in CASES))
            self.save(BROKEN)
        shutil.rmtree(self.base)
        shutil.copytree(self.saved(variant), self.base, symlinks=True)


def _rewrite(world: World, changes: Iterable[tuple[str, Case]]) -> None:
    project = world.project
    stored = {record["id"]: record for record in project.records()}
    backend = open_backend(project.store_path)
    for record_id, case in changes:
        current = stored[record_id]
        changed = Record(**current)
        changed.pop("derived", None)
        changed["payload"] = case.apply(current["payload"])
        backend.write_record(with_revision(changed), expected_revision=current["revision"])


@dataclass(frozen=True)
class Outcome:
    code: int | str
    text: str


Surface = Callable[[World], Outcome]


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def _evidence(world_base: Path, subject: str) -> Path:
    path = world_base / f"evidence-{subject}.json"
    evidence = {
        "subject": subject,
        "kind": "deliver",
        "result": "pass",
        "verdict": "pass",
        "evidence": "done",
    }
    path.write_text(json.dumps(evidence), encoding="utf-8")
    return path


def _transcripts(base: Path) -> None:
    path = base / "transcripts" / "proj" / "s1.jsonl"
    path.parent.mkdir(parents=True)
    events = [
        {"type": "user", "sessionId": "s1", "cwd": str(base / "repo"), "timestamp": stamp}
        for stamp in ("2000-01-01T00:00:00Z", "2100-01-01T00:00:00Z")
    ]
    path.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")


def _phase(project: Project, slug: str, ordinal: int, *states: str) -> None:
    record = create(
        project,
        "score:phase",
        slug,
        {"title": slug, "ordinal": ordinal, "effort": EFFORT},
        PHASE_BODY.format(slug=slug, root=project.project_root),
    )
    for state in states:
        project.update(record["id"], record_type="score:phase", transition=state)


def _landing(project: Project, phase: str, head: str) -> None:
    create(
        project,
        "conductor:landing",
        phase,
        {
            "phase": phase,
            "effort": EFFORT,
            "number": 7,
            "url": "https://github.com/o/r/pull/7",
            "head_sha": head,
            "result": "success",
        },
    )


def _plant_reviews(project: Project, spec: Record, design: Record) -> None:
    sources: list[Record] = []
    steps: tuple[tuple[Step, Record], ...] = (
        ("spec", spec),
        ("design", design),
        ("tasks", design),
    )
    for step, artifact in steps:
        current = project.get(artifact["id"])
        fingerprint = step_input_fingerprint(step, current, sources, project.records(), phase=PHASE)
        review = plant(
            project,
            "score:step-review",
            f"{PHASE}-{step}-{fingerprint[:16]}",
            {
                "effort": EFFORT,
                "phase": PHASE,
                "step": step,
                "reviewed_artifact": current["id"],
                "reviewed_revision": current["revision"],
                "input_fingerprint": fingerprint,
                "source_reviews": [source["id"] for source in sources],
                "authority": "user-approval",
                "basis": "Approved in the fixture.",
            },
        )
        if step != "tasks":
            sources.append(review)


def _seed(project: Project, root: Path) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    create(
        project,
        "score:effort",
        EFFORT,
        {"goal": "g", "kind": "deliver", "autonomy": "auto-plan"},
    )
    position: JsonObject = {"position": "midway", "scope": "effort", "effort": EFFORT}
    plant(project, "score:position", EFFORT, position)
    _phase(project, DONE_PHASE, 0, "in_progress", "done")
    _phase(project, PHASE, 1, "in_progress")
    _phase(project, MANUAL_PHASE, 2, "in_progress")
    _phase(project, LANDED_PHASE, 3, "in_progress")
    spec = plant(
        project,
        "score:specification",
        PHASE,
        {"weight": "full", "phase": PHASE, "effort": EFFORT, "requirements": ["R1", "R2"]},
        SPEC_BODY,
    )
    idea: JsonObject = {"status": "open", "effort": EFFORT, "kind": "deliver"}
    create(project, "composer:idea", "later", idea)
    design = plant(
        project, "score:design", PHASE, {"phase": PHASE, "effort": EFFORT, "decisions": []}
    )

    done = create(project, WORK_ITEM, "t0", _work_item(DONE_PHASE), ITEM_BODY)
    for state in ("in_progress", "done"):
        done = project.update(done["id"], record_type=WORK_ITEM, transition=state)
    finished = plant(project, ACCEPTANCE, "t0", _acceptance(DONE_PHASE))
    create(project, CHECK_RUN, "t0", _check_run(finished["id"]))

    old_item = create(project, WORK_ITEM, "a", {**_work_item(PHASE), "title": "First"}, ITEM_BODY)
    item = project.supersede(old_item["id"], record_type=WORK_ITEM, payload={"title": "Task"})
    closing = _work_item(PHASE, depends_on=["a"], requirements=["R2"])
    closer = create(project, WORK_ITEM, "z", closing, ITEM_BODY.replace("R1", "R2"))
    old_acceptance = plant(project, ACCEPTANCE, "a", {**_acceptance(PHASE), "criterion": "first"})
    _predecessor, acceptance = succeed(project, old_acceptance, {"criterion": "R1 holds"})
    plant(project, ACCEPTANCE, "z", {**_acceptance(PHASE), "requirement": "R2"})
    first = {**_check_run(acceptance["id"]), "revision": "first", "runner": "orchestra"}
    old_run = create(project, CHECK_RUN, "a", first)
    run = project.correct(old_run["id"], payload={"revision": "abc123"})["record"]

    manual_item = create(project, WORK_ITEM, "m", _work_item(MANUAL_PHASE), ITEM_BODY)
    project.update(manual_item["id"], record_type=WORK_ITEM, transition="in_progress")
    manual = plant(project, ACCEPTANCE, "m", _acceptance(MANUAL_PHASE, "manual"))
    create(project, CHECK_RUN, "m", _check_run(manual["id"], "manual"))
    _landing(project, LANDED_PHASE, _git(root, "rev-parse", "HEAD"))
    _plant_reviews(project, spec, design)
    replaced = {
        WORK_ITEM: old_item["id"],
        ACCEPTANCE: old_acceptance["id"],
        CHECK_RUN: old_run["id"],
    }
    live = {WORK_ITEM: item["record"]["id"], ACCEPTANCE: acceptance["id"], CHECK_RUN: run["id"]}
    return replaced, live, {"z": closer["id"], "t0": done["id"]}


def _copies(project: Project, replaced: Mapping[str, str], live_run: str) -> dict[str, str]:
    """One more replaced record for each case, so that one store holds every broken field."""
    backend = open_backend(project.store_path)
    stored = {record["id"]: record for record in project.records()}

    def insert(source: str, relationships: dict[str, list[str]]) -> str:
        record = Record(**stored[source])
        record.pop("derived", None)
        record["id"] = backend.new_id()
        record["relationships"] = relationships
        return backend.create_record(with_revision(record))["id"]

    copies = {
        case.name: insert(
            replaced[case.record_type], stored[replaced[case.record_type]]["relationships"]
        )
        for case in CASES
    }
    corrected = [copies[case.name] for case in CASES if case.record_type == CHECK_RUN]
    insert(live_run, {"corrects": corrected})
    return copies


def _verify(project: Project, root: Path) -> None:
    head = _git(root / ".worktrees" / PHASE, "rev-parse", "HEAD")
    noop = {**_check_run(f"{PHASE}-noop"), "revision": head, "check": "noop"}
    create(project, CHECK_RUN, f"{PHASE}-noop", noop)
    _landing(project, PHASE, head)
    create(
        project,
        "conductor:proof-packet",
        PHASE,
        {"phase": PHASE, "effort": EFFORT, "revision": head, "base": "main", "kind": "claims"},
        "## Look\nl\n\n## Machine\nm\n\n## Attention\nnone\n\n## Diff\n1 file changed\n",
    )
    review = {
        **_check_run(f"{PHASE}-review", "review"),
        "revision": head,
        "evidence_kind": "review",
    }
    create(project, CHECK_RUN, f"{PHASE}-review", review)


def _stage(world: World, stage: str) -> World:
    staged = replace(
        world, stage=stage, head=_git(world.root / ".worktrees" / PHASE, "rev-parse", "HEAD")
    )
    staged.save(INTACT)
    return staged


def _build(base: Path) -> dict[str, World]:
    """One store walks through every stage, because its records hold absolute paths."""
    root = base / "repo"
    project = make_project(root)
    (root / "orchestra.toml").write_text(CONFIG, encoding="utf-8")
    (root / ".gitignore").write_text(".worktrees/\n.canon/\n", encoding="utf-8")
    _git(root, "add", "orchestra.toml", ".gitignore")
    _git(root, "commit", "-qm", "base")
    _git(root, "branch", "-M", "main")
    (root / ".worktrees").mkdir()
    for slug in (PHASE, LANDED_PHASE):
        _git(root, "worktree", "add", "-q", "-b", f"phase/{slug}", str(root / ".worktrees" / slug))
    _transcripts(base)
    replaced, live, tasks = _seed(project, root)
    preview = preview_run(project, EFFORT, PHASE, "phase")
    run = plant(
        project,
        "score:run",
        f"{EFFORT}-phase-fixture",
        {
            "effort": preview.effort,
            "operation": preview.operation,
            "phases": list(preview.phases),
            "requested_steps": list(preview.requested_steps),
            "definition_version": "1",
        },
    )
    broken = _copies(project, replaced, live[CHECK_RUN])
    landed_head = _git(root, "rev-parse", f"phase/{LANDED_PHASE}")
    seeded = World("", base, replaced, broken, live, tasks, run["subject"], landed_head)
    worlds = {"planned": _stage(seeded, "planned")}

    wave.start(project, root, PHASE)
    with TestClient(create_app(project)) as client:
        snapshot = client.get("/api/snapshot")
    assert snapshot.status_code == 200, snapshot.text
    effort = next(row for row in snapshot.json()["efforts"] if row["effort"] == EFFORT)
    worlds["running"] = _stage(
        replace(seeded, needs=effort["needs_you"][0]["id"], backlog=effort["backlog"][0]["id"]),
        "running",
    )

    first = land_and_close(project, root, "a", _evidence(base, "a"))
    assert first.closure.state == "done", first.closure.reasons
    worlds["closing-planned"] = _stage(seeded, "closing-planned")

    project.update(
        tasks["z"],
        record_type=WORK_ITEM,
        payload={"assignee": "inline", "write_root": str(root / ".worktrees" / PHASE)},
        transition="in_progress",
    )
    worlds["closing-running"] = _stage(seeded, "closing-running")

    second = land_and_close(project, root, "z", _evidence(base, "z"))
    assert second.closure.state == "done", second.closure.reasons
    _verify(project, root)
    worlds["verified"] = _stage(seeded, "verified")
    return worlds


@pytest.fixture(scope="module")
def worlds(tmp_path_factory: pytest.TempPathFactory) -> dict[str, World]:
    return _build(tmp_path_factory.mktemp("replaced") / "world")


class _MergedPullRequest:
    def __init__(self, head: str) -> None:
        self.head = head

    def pull_request_state(self, number: int) -> tuple[str, str]:
        return "MERGED", self.head


def _no_remote_checks(
    root: Path, pull_request_url: str, config: ProjectConfig
) -> merge_evidence.EvidenceSnapshot:
    return merge_evidence.EvidenceSnapshot(head=_git(root, "rev-parse", "HEAD"))


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, worlds: dict[str, World]) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("ORCHESTRA_SIGNED_BY", "tester")
    for name in ("ORCHESTRA_STORE", "CANON_STORE"):
        monkeypatch.delenv(name, raising=False)
    head = worlds["running"].landed_head
    monkeypatch.setattr(close_cli, "github_client", lambda repo: _MergedPullRequest(head))
    monkeypatch.setattr(merge_evidence, "collect_evidence", _no_remote_checks)


def _forget_catalog() -> None:
    view_store._catalog_cache.clear()


def _run_main(world: World, argv: list[str]) -> Outcome:
    out, err = io.StringIO(), io.StringIO()
    previous = Path.cwd()
    stdin = sys.stdin
    sys.stdin = io.StringIO("")
    code: int | str
    try:
        with redirect_stdout(out), redirect_stderr(err):
            os.chdir(world.root)
            try:
                code = main(argv)
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else str(exc.code)
            except Exception:
                code = "traceback"
                err.write(traceback.format_exc())
    finally:
        sys.stdin = stdin
        os.chdir(previous)
    return Outcome(code, out.getvalue() + err.getvalue())


def _fill(world: World, template: str) -> str:
    values: dict[str, Callable[[], str]] = {
        "{run}": lambda: world.run,
        "{item_revision}": lambda: world.project.get(world.live[WORK_ITEM])["revision"],
        "{acceptance}": lambda: world.live[ACCEPTANCE],
        "{acceptance_revision}": lambda: world.project.get(world.live[ACCEPTANCE])["revision"],
        "{evidence_a}": lambda: str(_evidence(world.base, "a")),
        "{evidence_z}": lambda: str(_evidence(world.base, "z")),
        "{transcripts}": lambda: str(world.base / "transcripts"),
        "{tree}": lambda: str(world.root / ".worktrees" / PHASE),
        "{spec}": lambda: world.project.resolve("score:specification", PHASE)["id"],
    }
    return values[template]() if template in values else template


def _cli(*args: str) -> Surface:
    def surface(world: World) -> Outcome:
        return _run_main(world, [_fill(world, arg) for arg in args])

    return surface


def _workflow_start(world: World) -> Outcome:
    preview = _run_main(world, ["workflow", "preview", EFFORT, PHASE, "phase", "--json"])
    if preview.code != 0:
        return preview
    token = json.loads(preview.text)["snapshot_token"]
    return _run_main(
        world, ["workflow", "start", EFFORT, PHASE, "phase", "--snapshot-token", token]
    )


def _client(world: World) -> TestClient:
    return TestClient(create_app(world.project), raise_server_exceptions=False)


def _request(world: World, method: str, path: str, body: dict[str, str] | None = None) -> Outcome:
    with _client(world) as client:
        response = client.request(method, path, json=body)
    return Outcome(response.status_code, response.text)


def _get(path: str) -> Surface:
    def surface(world: World) -> Outcome:
        filled = path.format(
            a=world.live[WORK_ITEM],
            z=world.tasks["z"],
            t0=world.tasks["t0"],
            acceptance=world.live[ACCEPTANCE],
            run=world.live[CHECK_RUN],
            needs=world.needs,
            backlog=world.backlog,
        )
        return _request(world, "GET", filled)

    return surface


def _sign(world: World) -> Outcome:
    body = {"effort": EFFORT, "id": world.needs, "action": "sign"}
    return _request(world, "POST", "/api/needs", body)


def _dismiss_backlog(world: World) -> Outcome:
    body = {"effort": EFFORT, "id": world.backlog, "action": "dismiss", "reason": "obsolete"}
    return _request(world, "POST", "/api/backlog", body)


@dataclass(frozen=True)
class Check:
    stage: str
    name: str
    surface: Surface
    code: int = 0

    @property
    def id(self) -> str:
        return f"{self.stage}: {self.name}"


def _command(line: str, stage: str = "running", code: int = 0) -> Check:
    return Check(stage, line, _cli(*shlex.split(line)), code)


def _route(path: str, stage: str = "running") -> Check:
    return Check(stage, path, _get(path), 200)


def _running(*lines: str) -> tuple[Check, ...]:
    return tuple(_command(line) for line in lines)


REVIEW_BRIEF = "review-brief --phase ph --base main --cwd {tree}"
LAND = "land --phase ph --cwd {tree}"
WORKFLOW_STATUS = _command("workflow status {run}")
WORKFLOW_NEXT = _command("workflow next {run}")
TASK_LAND = _command("task land a --evidence {evidence_a}")
CLOSING_WAVE = _command("wave start ph", "closing-planned")
CLOSING_LAND = _command("task land z --evidence {evidence_z}", "closing-running")

CHECKS: tuple[Check, ...] = (
    *_running("handoff", "status", "view plan", "view status", "view verification"),
    *_running("view roadmap", "view architecture", "brief a", "declared-paths ph"),
    *_running("analyze ph --stage spec", "analyze ph --stage design", "analyze ph --stage plan"),
    _command("gate ph", code=1),
    _command("analyze ph --stage close", code=1),
    *_running("metrics phases", "metrics repairs --since 2000-01-01", "metrics compare p0"),
    *_running(REVIEW_BRIEF, "store scan", "sessions report --records {transcripts}"),
    *_running("verify trail", "workflow preview ef ph phase"),
    WORKFLOW_STATUS,
    WORKFLOW_NEXT,
    *_running("workflow brief ph spec", "workflow brief ph design"),
    *_running("workflow brief ph tasks", "workflow brief ph execute"),
    _command("workflow brief ph verify", code=2),
    _command("workflow brief ph land", code=2),
    Check("running", "workflow start", _workflow_start, 2),
    _command(
        "workflow review ph spec --artifact {spec} --authority user-approval --basis ok",
        code=2,
    ),
    _command(
        "workflow amend-check {acceptance} --expected-revision {acceptance_revision}"
        " --basis same --equivalent-command 'true && true'",
        code=2,
    ),
    _command("wave end ph"),
    TASK_LAND,
    *_running("task resume a", "task redispatch a --expected-revision {item_revision}"),
    *_running("repair plan --phase ph"),
    _command(LAND, code=5),
    *_running("close --phase pl", "close --all", "store recover-evidence"),
    *_running("effort autonomy ef gated"),
    *(
        _route(path)
        for path in (
            "/api/token",
            "/api/snapshot",
            "/api/areas",
            "/api/product",
            "/api/architecture",
            "/api/hub",
            "/api/phase?effort=ef&phase=ph",
            "/api/phase?effort=ef&phase=p0",
            "/api/task?id={a}",
            "/api/task?id={t0}",
            "/api/journal?effort=ef",
            "/api/record?id={a}",
            "/api/requirement?effort=ef&phase=ph&id=R1",
            "/api/needs?effort=ef&id={needs}",
            "/api/backlog?effort=ef&id={backlog}",
        )
    ),
    Check("running", "sign need", _sign, 200),
    Check("running", "dismiss backlog", _dismiss_backlog, 200),
    _command("wave start ph", "planned"),
    CLOSING_WAVE,
    CLOSING_LAND,
    _command("gate ph", "verified"),
    _command(LAND, "verified", code=1),
    _command("merge-evidence --phase ph", "verified", code=1),
    _command("analyze ph --stage close", "verified"),
    _command(REVIEW_BRIEF, "verified"),
    _command("workflow status {run}", "verified"),
    _command("workflow next {run}", "verified"),
    _command("workflow brief ph verify", "verified"),
    _command("workflow brief ph land", "verified"),
    _route("/api/phase?effort=ef&phase=ph", "verified"),
    _route("/api/snapshot", "verified"),
)


def _observe(world: World, surface: Surface, variant: str = INTACT) -> Outcome:
    world.restore(variant)
    _forget_catalog()
    return surface(world)


def _names(text: str, record_id: str, field: str) -> bool:
    return re.search(rf"{re.escape(record_id)}\b[^\n]*\b{field}\b", text) is not None


def _assert_unchanged(before: Outcome, after: Outcome, bad: Mapping[str, str]) -> None:
    named = [record_id for record_id, field in bad.items() if _names(after.text, record_id, field)]
    assert (after.code, named) == (before.code, []), after.text.strip()[-600:]


@pytest.mark.parametrize("check", CHECKS, ids=[check.id for check in CHECKS])
def test_bad_replaced_records_change_no_outcome(worlds: dict[str, World], check: Check) -> None:
    world = worlds[check.stage]
    before = _observe(world, check.surface)
    assert before.code == check.code, before.text[-1500:]

    after = _observe(world, check.surface, BROKEN)

    _assert_unchanged(before, after, {world.broken[case.name]: case.field for case in CASES})


@pytest.mark.parametrize("value", [5, ["ph"], None], ids=["number", "list", "null"])
def test_superseded_predecessor_with_non_text_phase_keeps_workflow_status(
    worlds: dict[str, World], value: JsonValue
) -> None:
    world = worlds[WORKFLOW_STATUS.stage]
    before = _observe(world, WORKFLOW_STATUS.surface)
    world.restore()
    record_id = world.replaced[WORK_ITEM]
    _rewrite(world, [(record_id, Case(WORK_ITEM, "phase", value))])
    _forget_catalog()

    after = WORKFLOW_STATUS.surface(world)

    assert before.code == 0, before.text[-1500:]
    _assert_unchanged(before, after, {record_id: "phase"})


@pytest.mark.parametrize(
    ("route", "record_type"),
    [("task", WORK_ITEM), *(("record", record_type) for record_type in TYPES)],
)
def test_direct_request_for_each_broken_record_reports_not_found(
    worlds: dict[str, World], route: str, record_type: str
) -> None:
    world = worlds["running"]
    world.restore(BROKEN)
    _forget_catalog()
    ids = {case.name: world.broken[case.name] for case in CASES if case.record_type == record_type}

    with _client(world) as client:
        answers = {
            name: client.get(f"/api/{route}?id={record_id}") for name, record_id in ids.items()
        }

    assert {
        name: (answer.status_code, answer.text[:200])
        for name, answer in answers.items()
        if answer.status_code != 404 or "not found" not in answer.text
    } == {}


@pytest.mark.parametrize("record_type", TYPES)
def test_direct_request_for_an_intact_replaced_record_returns_it(
    worlds: dict[str, World], record_type: str
) -> None:
    world = worlds["running"]

    answer = _observe(
        world, lambda w: _request(w, "GET", f"/api/record?id={w.replaced[record_type]}")
    )

    assert answer.code == 200, answer.text


def test_review_brief_skips_bad_check_run_corrected_under_another_subject(
    worlds: dict[str, World],
) -> None:
    world = worlds["verified"]
    world.restore()
    criterion = f"{PHASE}-review"
    failed = {**_check_run(criterion, "review"), "revision": world.head, "result": "fail"}
    original = create(world.project, CHECK_RUN, criterion, failed)
    world.project.correct(original["id"], subject=f"{criterion}-moved", payload={"result": "pass"})
    review = _command(REVIEW_BRIEF, "verified").surface
    before = review(world)
    _rewrite(world, [(original["id"], Case(CHECK_RUN, "effort", 5))])

    after = review(world)

    assert before.code == 0, before.text[-1500:]
    _assert_unchanged(before, after, {original["id"]: "effort"})


LIVE_CASES: tuple[Case, ...] = (
    Case(WORK_ITEM, "phase", 5),
    Case(WORK_ITEM, "effort", missing=True),
    Case(ACCEPTANCE, "phase", 5),
    Case(ACCEPTANCE, "verify_command", missing=True),
    Case(CHECK_RUN, "effort", 5),
    Case(CHECK_RUN, "result", missing=True),
)
LIVE_CHECKS: tuple[Check, ...] = (
    _command("workflow brief ph execute"),
    WORKFLOW_STATUS,
    WORKFLOW_NEXT,
    TASK_LAND,
    CLOSING_WAVE,
    CLOSING_LAND,
    _route("/api/task?id={z}"),
    _route("/api/snapshot"),
)


@pytest.mark.parametrize("check", LIVE_CHECKS, ids=[check.id for check in LIVE_CHECKS])
@pytest.mark.parametrize("case", LIVE_CASES, ids=[case.name for case in LIVE_CASES])
def test_bad_live_record_still_fails_and_names_record_and_field(
    worlds: dict[str, World], case: Case, check: Check
) -> None:
    world = worlds[check.stage]
    world.restore()
    record_id = world.live[case.record_type]
    _rewrite(world, [(record_id, case)])
    _forget_catalog()

    outcome = check.surface(world)

    assert outcome.code not in (0, 200, "traceback"), outcome.text[-1500:]
    assert _names(outcome.text, record_id, case.field), outcome.text[-1500:]

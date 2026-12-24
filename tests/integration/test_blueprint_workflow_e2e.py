"""Compile one blueprint, build, repair, verify, land Ready and Draft, then close."""

from __future__ import annotations

import base64
import json
import sqlite3
import subprocess
import time
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort

from orchestra.canon.content import content_digest
from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.canon.validation import ValidationError
from orchestra.conductor.landing.land import detect_contract_deviations
from orchestra.score.planning.artifact_records import export, publish
from orchestra.score.planning.artifacts import compute_blueprint_contract_sha256
from orchestra.score.planning.blueprint import (
    BLUEPRINT_DOMAINS,
    compute_contract_sha256,
    contract_requirements,
    read_blueprint,
)
from orchestra.stage.deliver import preflight
from orchestra.tools.github import GitHubGh
from orchestra.tools.testing import ScriptedRun, scripted
from tests.interfaces.interfaces_support import Result, invoke

EFFORT = "p53"
READY = "p53-ready"
DRAFT = "p53-draft"
ITEM = "build-workflow"
CONTRACT = "R1: The workflow lands through the CLI."
READY_URL = "https://github.com/o/r/pull/7"
DRAFT_URL = "https://github.com/o/r/pull/8"
ARTIFACT = f".orchestra/artifacts/{READY}/note.txt"
REVIEW_PASS = """\
verdict: PASS
findings: []
integration:
  interfaces: cli
  assumptions: none
  invariants: parent writes records
  conflicts:
"""

POLICY = """\
[verify.unit]
runner = ["true", "{tests}", "{report}"]

[land]
adapter = "github-pr"
merge = "human"

[checks.tests]
kind = "dynamic"
command = "true"
gate = "block"

[checks.lint]
kind = "static"
command = "true"
gate = "advise"

[checks.review]
kind = "review"
plugin = "review"
gate = "block"

[levels.phase]
trigger = "phase-verify"
budget = 60
checks = ["tests", "lint", "review"]

[checks.unblocked]
kind = "static"
command = "test ! -e @BLOCK@"

[levels.task]
trigger = "task-close"
budget = 60
checks = ["lint"]

[levels.land]
trigger = "land"
budget = 60
checks = ["unblocked"]
"""


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _commit_file(cwd: Path, relative: str, text: str, message: str) -> str:
    target = cwd / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    _git(cwd, "add", relative)
    _git(cwd, "commit", "-qm", message)
    return _git(cwd, "rev-parse", "HEAD")


def _phase_body(root: Path, phase: str) -> str:
    worktree = root / ".worktrees" / phase
    return (
        "## Problem\n\nShip the workflow.\n\n"
        "## Approach\n\nUse the CLI.\n\n"
        "## Exit criteria\n\n- Landed\n\n"
        "## Landing\n\n"
        f"- Repo: `{root}`\n"
        f"- Worktree: `{worktree}`\n"
        f"- Branch: `phase/{phase}`\n"
        "- Base: `main`\n"
    )


def _add_worktree(root: Path, phase: str) -> Path:
    worktree = root / ".worktrees" / phase
    _git(root, "branch", f"phase/{phase}", "main")
    worktree.parent.mkdir(exist_ok=True)
    _git(root, "worktree", "add", "-q", str(worktree), f"phase/{phase}")
    return worktree


def _orchestra(cwd: Path, store: Path, *args: str) -> Result:
    return invoke("orchestra", [*args, "--store", str(store)], cwd)


def _json_object(result: Result) -> JsonObject:
    assert result.code == 0, result.err + result.out
    parsed: JsonValue = json.loads(result.out)
    assert isinstance(parsed, dict)
    return parsed


def _object(value: JsonValue) -> JsonObject:
    assert isinstance(value, dict)
    return value


def _text(payload: JsonObject, key: str) -> str:
    value = payload[key]
    assert isinstance(value, str)
    return value


def _strings(payload: JsonObject, key: str) -> list[str]:
    value = payload[key]
    assert isinstance(value, list)
    texts: list[str] = []
    for item in value:
        assert isinstance(item, str)
        texts.append(item)
    return texts


def _for_phase(project: Project, record_type: str, phase: str) -> list[Record]:
    matched: list[Record] = []
    for record in project.records():
        if record["record_type"] == record_type and record["payload"].get("phase") == phase:
            matched.append(record)
    return matched


def _compile_blueprint(project: Project, phase: str) -> str:
    body = (
        "## Contract\n\n"
        f"{CONTRACT}\n\n"
        "## Implementation Plan\n\n"
        "Build one work item, repair in parallel, then land.\n"
    )
    source = project.project_root.parent / f"{phase}-blueprint.md"
    source.write_text(body, encoding="utf-8")
    hashed = invoke("orchestra", ["blueprint-hash", str(source)], project.project_root)
    assert hashed.code == 0, hashed.err
    digest = hashed.out.strip()
    assert digest == compute_contract_sha256(body_sections(body)["Contract"])
    create(
        project,
        "score:blueprint",
        f"{phase}-blueprint",
        {
            "phase": phase,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1"],
            "protected_paths": [],
            "template_version": 1,
            "contract_sha256": digest,
        },
        body,
    )
    return digest


def _wait_for_levels(tree: Path, run_id: str) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        polled = invoke(
            "orchestra", ["levels", "poll", "--cwd", str(tree), "--run-id", run_id], tree
        )
        if polled.code != 3:
            assert polled.code == 0, polled.err + polled.out
            return
        time.sleep(0.1)
    pytest.fail("levels run did not finish")


def _verify_and_review(root: Path, tree: Path, phase: str, scratch: Path) -> None:
    started = _json_object(
        _orchestra(
            tree,
            root,
            "levels",
            "start",
            "--trigger",
            "phase-verify",
            "--phase",
            phase,
            "--cwd",
            str(tree),
        )
    )
    run_id = _text(started, "run_id")
    _wait_for_levels(tree, run_id)
    collected = _orchestra(
        tree,
        root,
        "levels",
        "collect",
        "--run-id",
        run_id,
        "--phase",
        phase,
        "--effort",
        EFFORT,
        "--cwd",
        str(tree),
    )
    assert collected.code == 4, collected.err + collected.out
    head = _git(tree, "rev-parse", "HEAD")
    brief = _orchestra(
        tree,
        root,
        "review-brief",
        "--phase",
        phase,
        "--base",
        "main",
        "--phase-head",
        head,
        "--cwd",
        str(tree),
    )
    assert brief.code == 0, brief.err
    review = scratch / "review.yaml"
    review.write_text(REVIEW_PASS, encoding="utf-8")
    recorded = _orchestra(
        tree,
        root,
        "levels",
        "record",
        "--check",
        "review",
        "--trigger",
        "phase-verify",
        "--phase",
        phase,
        "--effort",
        EFFORT,
        "--input",
        str(review),
        "--cwd",
        str(tree),
    )
    assert recorded.code == 0, recorded.err + recorded.out


class _ScriptedGh:
    def __init__(self) -> None:
        self.run: ScriptedRun | None = None

    def __call__(
        self,
        root: Path,
        remote: str = "origin",
        adapter_config: Mapping[str, object] | None = None,
    ) -> GitHubGh:
        scripted_run = self.run
        assert scripted_run is not None
        return GitHubGh(root, remote, adapter_config, run=scripted_run)


def _ready_responses(head: str) -> ScriptedRun:
    branch = f"phase/{READY}"
    title = f"Ready landing ({READY})"
    return scripted(
        GitHubGh,
        {
            ("gh", "pr", "list", "--head", branch, "--state", "open", "--json", "number,url"): "[]",
            (
                "gh",
                "pr",
                "create",
                "--base",
                "main",
                "--head",
                branch,
                "--title",
                title,
                "--body-file",
                "-",
            ): f"{READY_URL}\n",
            ("gh", "pr", "view", READY_URL, "--json", "number,url"): json.dumps(
                {"number": 7, "url": READY_URL}
            ),
            ("gh", "pr", "view", "7", "--json", "headRefOid"): json.dumps({"headRefOid": head}),
            ("gh", "pr", "checks", "7", "--json", "name,state,bucket"): json.dumps(
                [{"name": "CI", "state": "SUCCESS", "bucket": "pass"}]
            ),
        },
    )


def _draft_responses() -> ScriptedRun:
    branch = f"phase/{DRAFT}"
    title = f"Draft landing ({DRAFT})"
    return scripted(
        GitHubGh,
        {
            ("gh", "pr", "list", "--head", branch, "--state", "open", "--json", "number,url"): "[]",
            (
                "gh",
                "pr",
                "create",
                "--base",
                "main",
                "--head",
                branch,
                "--title",
                title,
                "--body-file",
                "-",
                "--draft",
            ): f"{DRAFT_URL}\n",
            ("gh", "pr", "view", DRAFT_URL, "--json", "number,url"): json.dumps(
                {"number": 8, "url": DRAFT_URL}
            ),
        },
    )


def _merged_responses(head: str) -> ScriptedRun:
    return scripted(
        GitHubGh,
        {
            ("gh", "pr", "view", "7", "--json", "state,headRefOid"): json.dumps(
                {"state": "MERGED", "headRefOid": head}
            )
        },
    )


def _create_calls(run: ScriptedRun) -> list[tuple[str, ...]]:
    return [call for call in run.calls if call[:3] == ("gh", "pr", "create")]


def _lane_names(started: JsonObject) -> tuple[list[str], list[str]]:
    lanes = started["lanes"]
    assert isinstance(lanes, list)
    assert len(lanes) == 2
    names: list[str] = []
    fingerprints: list[str] = []
    for lane in lanes:
        assert isinstance(lane, dict)
        name = lane["name"]
        files = lane["files"]
        lane_fingerprints = lane["failure_fingerprints"]
        write_root = lane["write_root"]
        assert isinstance(name, str)
        assert isinstance(write_root, str)
        assert isinstance(files, list) and len(files) == 1
        relative = files[0]
        assert isinstance(relative, str)
        assert isinstance(lane_fingerprints, list)
        names.append(name)
        for fingerprint in lane_fingerprints:
            assert isinstance(fingerprint, str)
            fingerprints.append(fingerprint)
        text = "A = 2\n" if relative.endswith("a.py") else "B = 2\n"
        _commit_file(Path(write_root), relative, text, f"repair {relative}")
    return names, fingerprints


def test_blueprint_compiles_repairs_lands_and_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    root = tmp_path / "repo"
    project = make_project(root)
    assert project.project_root.resolve() == root.resolve()
    block = tmp_path / "block-land"
    (root / "orchestra.toml").write_text(POLICY.replace("@BLOCK@", str(block)), encoding="utf-8")
    (root / ".gitignore").write_text(".worktrees/\n", encoding="utf-8")
    _git(root, "add", "orchestra.toml", ".gitignore")
    _git(root, "commit", "-qm", "land policy")
    _commit_file(root, "src/a.py", "A = 1\n", "init a")
    _commit_file(root, "src/b.py", "B = 1\n", "init b")
    _git(root, "branch", "-M", "main")
    origin = root.parent / f"{root.name}-origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    _git(root, "remote", "add", "origin", str(origin))

    seed_effort(project, EFFORT, READY)
    ready_phase = project.resolve("score:phase", READY)
    project.update(
        ready_phase["id"],
        payload={"title": "Ready landing"},
        body=_phase_body(root, READY),
    )
    digest = _compile_blueprint(project, READY)
    stored = project.resolve("score:blueprint", f"{READY}-blueprint")
    payload = stored["payload"]
    assert _text(payload, "contract_sha256") == digest
    assert _text(payload, "phase") == READY
    assert _text(payload, "effort") == EFFORT
    domain = _text(payload, "domain")
    assert domain in BLUEPRINT_DOMAINS
    assert domain == "general"
    assert _strings(payload, "protected_paths") == []
    body = stored.get("body")
    assert isinstance(body, str)
    contract = body_sections(body)["Contract"]
    assert compute_contract_sha256(contract) == digest
    blueprint = read_blueprint(stored)
    assert blueprint.contract_sha256 == digest
    assert _strings(payload, "requirements") == [
        requirement_id for requirement_id, _requirement in contract_requirements(contract)
    ]
    assert blueprint.requirements == ("R1",)

    ready_tree = _add_worktree(root, READY)
    create(
        project,
        "score:work-item",
        ITEM,
        {
            "title": "Build the workflow",
            "assignee": "agent",
            "effort": EFFORT,
            "phase": READY,
            "requirements": ["R1"],
        },
        "## Description\n\nBuild the workflow.\n",
    )
    ready_items = _for_phase(project, "score:work-item", READY)
    assert len(ready_items) == 1
    assert ready_items[0]["subject"] == ITEM
    assert not ITEM.startswith(("fix-", "verify-"))

    started_wave = _json_object(_orchestra(root, root, "wave", "start", READY, "--json"))
    tasks = started_wave["tasks"]
    assert isinstance(tasks, list) and len(tasks) == 1
    task = tasks[0]
    assert isinstance(task, dict)
    assert task["task"] == ITEM
    write_root = Path(_text(task, "write_root"))
    note = write_root / ARTIFACT
    note.parent.mkdir(parents=True)
    note.write_text("note\n", encoding="utf-8")
    evidence = tmp_path / "evidence.json"
    evidence.write_text(
        json.dumps(
            {
                "subject": ITEM,
                "kind": "deliver",
                "result": "pass",
                "verdict": "pass",
                "evidence": "built",
            }
        ),
        encoding="utf-8",
    )
    landed = _orchestra(root, root, "task", "land", ITEM, "--evidence", str(evidence))
    assert landed.code == 0, landed.err + landed.out
    merged_wave = _orchestra(root, root, "wave", "end", READY)
    assert merged_wave.code == 0, merged_wave.err + merged_wave.out

    failures = tmp_path / "failures.json"
    failures.write_text(
        json.dumps(
            [
                {"fingerprint": "fail-a", "summary": "src/a.py is wrong", "files": ["src/a.py"]},
                {"fingerprint": "fail-b", "summary": "src/b.py is wrong", "files": ["src/b.py"]},
            ]
        ),
        encoding="utf-8",
    )
    planned = _json_object(
        _orchestra(
            root,
            root,
            "repair",
            "plan",
            "--phase",
            READY,
            "--failures-file",
            str(failures),
            "--json",
        )
    )
    assert planned["round"] == 1
    assert planned["tripped"] is False
    assert isinstance(planned["lanes"], list) and len(planned["lanes"]) == 2

    started_repair = _json_object(
        _orchestra(
            root,
            root,
            "repair",
            "start",
            "--phase",
            READY,
            "--failures-file",
            str(failures),
            "--json",
        )
    )
    assert started_repair["round"] == 1
    assert started_repair["tripped"] is False
    base_revision = _text(started_repair, "base_revision")
    lane_names, fingerprints = _lane_names(started_repair)
    end_args = [
        "repair",
        "end",
        "--phase",
        READY,
        "--round",
        "1",
        "--base-revision",
        base_revision,
        "--summary",
        "repaired both lanes",
        "--json",
    ]
    for lane_name in lane_names:
        end_args.extend(["--lane", lane_name])
    for fingerprint in fingerprints:
        end_args.extend(["--fingerprint", fingerprint, "--addressed", fingerprint])
    ended = _json_object(_orchestra(root, root, *end_args))
    assert ended["outcome"] == "repaired"
    assert ended["conflict_lane"] == ""
    repair_passes = _for_phase(project, "conductor:repair-pass", READY)
    assert len(repair_passes) == 1
    assert repair_passes[0]["payload"]["outcome"] == "repaired"
    assert repair_passes[0]["payload"]["round"] == 1

    assert project.resolve("score:work-item", ITEM)["lifecycle_state"] == "done"
    _verify_and_review(root, ready_tree, READY, tmp_path)
    head = _git(ready_tree, "rev-parse", "HEAD")
    gate = _orchestra(ready_tree, root, "gate", READY)
    assert gate.code == 0, gate.err + gate.out

    scripts = _ScriptedGh()
    monkeypatch.setattr("orchestra.conductor.landing.github_pr.GitHubGh", scripts)
    ready_run = _ready_responses(head)
    scripts.run = ready_run
    land_args = (
        "land",
        "--phase",
        READY,
        "--cwd",
        str(ready_tree),
        "--poll-interval",
        "1",
        "--timeout",
        "10",
    )
    block.write_text("", encoding="utf-8")
    refused_land = _orchestra(ready_tree, root, *land_args)
    assert refused_land.code == 1, refused_land.err + refused_land.out
    block.unlink()
    ready_land = _json_object(_orchestra(ready_tree, root, *land_args))
    [packet] = _for_phase(project, "conductor:proof-packet", READY)
    assert packet["payload"]["revision"] == head
    assert ready_land["draft"] is False
    assert ready_land["result"] == "success"
    ready_pull = _object(ready_land["pull_request"])
    assert ready_pull["number"] == 7
    [ready_create] = _create_calls(ready_run)
    assert "--draft" not in ready_create
    ready_landing = _for_phase(project, "conductor:landing", READY)
    landings = {record["payload"]["result"]: record["payload"] for record in ready_landing}
    assert len(ready_landing) == 2
    assert landings["success"]["number"] == 7
    assert landings["fail"]["head_sha"] == head

    draft_phase_body = _phase_body(root, DRAFT)
    create(
        project,
        "score:phase",
        DRAFT,
        {"title": "Draft landing", "ordinal": 2, "effort": EFFORT},
        draft_phase_body,
    )
    create(
        project,
        "score:work-item",
        "draft-note",
        {
            "title": "Leave a blocker",
            "assignee": "agent",
            "effort": EFFORT,
            "phase": DRAFT,
            "requirements": ["R1"],
        },
        "## Description\n\nNot done.\n",
    )
    _compile_blueprint(project, DRAFT)
    draft_tree = _add_worktree(root, DRAFT)
    draft_run = _draft_responses()
    scripts.run = draft_run
    draft_land = _json_object(
        _orchestra(
            draft_tree,
            root,
            "land",
            "--phase",
            DRAFT,
            "--draft",
            "--blocker-summary",
            "Circuit breaker tripped after round 1.",
            "--cwd",
            str(draft_tree),
            "--poll-interval",
            "1",
            "--timeout",
            "10",
        )
    )
    assert draft_land["draft"] is True
    assert draft_land["result"] == "blocked"
    [draft_create] = _create_calls(draft_run)
    assert "--draft" in draft_create
    draft_landing = _for_phase(project, "conductor:landing", DRAFT)
    assert len(draft_landing) == 1
    assert draft_landing[0]["payload"]["result"] == "blocked"
    assert _for_phase(project, "conductor:proof-packet", DRAFT) == []

    landed_phase = project.resolve("score:phase", READY)
    project.update(
        landed_phase["id"],
        body=f"{_phase_body(root, READY)}\n## Outcome\n\n### Landed\n\n- Landed\n\n### Deviations\n\nnone\n",
    )
    _git(root, "merge", "--squash", f"phase/{READY}")
    _git(root, "commit", "-qm", "merge ready")
    merged_run = _merged_responses(head)
    scripts.run = merged_run
    closed = _json_object(_orchestra(root, root, "close", "--phase", READY, "--cwd", str(root)))
    assert closed["ready"] is True
    assert closed["phase"] == READY
    assert project.resolve("score:phase", READY)["lifecycle_state"] == "done"
    assert project.resolve("score:phase", DRAFT)["lifecycle_state"] == "planned"
    assert project.list("score:position") == []
    assert (root / ARTIFACT).read_text(encoding="utf-8") == "note\n"
    assert not ready_tree.exists()
    assert {call[0] for call in [*ready_run.calls, *draft_run.calls, *merged_run.calls]} == {"gh"}

    with pytest.raises(ValidationError, match="retired") as refused:
        create(
            project,
            "score:acceptance",
            f"{READY}-acceptance",
            {
                "criterion": "c",
                "method": "check",
                "phase": READY,
                "effort": EFFORT,
                "verify_command": "true",
            },
        )
    assert refused.value.code == "retired_type"
    assert project.list("score:acceptance") == []


PIN_PHASE = "p53-pins"
PIN_ITEM = "read-pins"
PIN_TEXT = "LOCKED-PIN-SENTINEL\n"
PIN_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR42mNgYGAAAAAEAAHI6uv5AAAAAElFTkSuQmCC"
)
PIN_CONTRACT = "R1: Resolve the approved artifact pins."


def test_workflow_consumers_resolve_exact_pins_on_both_sides_of_a_newer_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    root = tmp_path / "repo"
    project = make_project(root)
    (root / "orchestra.toml").write_text(
        POLICY.replace("@BLOCK@", str(tmp_path / "block")), encoding="utf-8"
    )
    (root / ".gitignore").write_text(".worktrees/\n", encoding="utf-8")
    _git(root, "add", "orchestra.toml", ".gitignore")
    _git(root, "commit", "-qm", "policy")
    _git(root, "branch", "-M", "main")
    seed_effort(project, EFFORT, PIN_PHASE)
    phase = project.resolve("score:phase", PIN_PHASE)
    project.update(phase["id"], body=_phase_body(root, PIN_PHASE))
    text_pin = publish(project, "note", root / "note.md", PIN_TEXT.encode())["id"]
    image_pin = publish(project, "preview", root / "preview.png", PIN_PNG)["id"]
    body = (
        "## Contract\n\n"
        "### Requirements\n\n"
        f"- **R1:** {PIN_CONTRACT.removeprefix('R1: ')}\n\n"
        "### Proof intent\n\n"
        "- R1: tests/integration/test_blueprint_workflow_e2e.py\n\n"
        "### Non-goals\n\n"
        "- none\n\n"
        "## Implementation Plan\n\n"
        "### Touchpoints\n\n"
        "- orchestra/views/render.py\n\n"
        "### Local decisions\n\n"
        "- none\n\n"
        "### Risks and open questions\n\n"
        "- none\n\n"
        "## Architecture Updates\n\n"
        "none\n"
    )
    contract = body_sections(body)["Contract"]
    digest = compute_blueprint_contract_sha256(
        root, contract, artifact_pins=[text_pin, image_pin], project=project
    )
    create(
        project,
        "score:blueprint",
        f"{PIN_PHASE}-blueprint",
        {
            "phase": PIN_PHASE,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1"],
            "protected_paths": [],
            "template_version": 1,
            "contract_sha256": digest,
            "artifact_pins": [text_pin, image_pin],
        },
        body,
    )
    create(
        project,
        "score:work-item",
        PIN_ITEM,
        {
            "title": "Read the pins",
            "assignee": "agent",
            "effort": EFFORT,
            "phase": PIN_PHASE,
            "requirements": ["R1"],
            "depends_on": [],
        },
        "## Description\n\nRead the pins.\n\n## Approach\n\nExport the pinned revisions.\n",
    )
    tree = _add_worktree(root, PIN_PHASE)
    (tree / "decoy.md").write_text("CHECKOUT-DECOY\n", encoding="utf-8")

    def _assert_locked(when: str) -> None:
        checked = _orchestra(tree, root, "blueprint", "check", "--phase", PIN_PHASE)
        brief = invoke("orchestra", ["brief", PIN_ITEM], tree)
        review = _orchestra(
            tree,
            root,
            "review-brief",
            "--phase",
            PIN_PHASE,
            "--base",
            "main",
            "--phase-head",
            "HEAD",
        )
        repair = _orchestra(tree, root, "repair-brief", "--phase", PIN_PHASE)
        ready = preflight.prepare(project, root, PIN_PHASE)
        deviations = detect_contract_deviations(
            tree, project.records(), PIN_PHASE, (), project=project
        )
        assert checked.code == 0, f"{when}: {checked.err}"
        assert brief.code == 0, f"{when}: {brief.err}"
        assert review.code == 0, f"{when}: {review.err}"
        assert repair.code == 0, f"{when}: {repair.err}"
        assert ready.blueprint.artifact_pins == (text_pin, image_pin)
        assert deviations == ()
        for text in (brief.out, review.out, repair.out):
            assert PIN_TEXT.strip() in text
            assert "CHECKOUT-DECOY" not in text
            assert "NEWER-PIN-SENTINEL" not in text
            assert f"orchestra artifact export --id {image_pin}" in text
        assert export(project, text_pin, by_id=True) == PIN_TEXT.encode()
        destination = tmp_path / "pinned-preview.png"
        exported = invoke(
            "orchestra",
            ["artifact", "export", "--id", image_pin, "--output", str(destination)],
            tree,
        )
        assert exported.code == 0, f"{when}: {exported.err}"
        assert destination.read_bytes() == PIN_PNG

    _assert_locked("before publication")
    publish(project, "note", root / "note.md", b"NEWER-PIN-SENTINEL\n", supersedes=text_pin)
    _assert_locked("after publication")

    with closing(sqlite3.connect(project.store_path / "canon.db", isolation_level=None)) as db:
        db.execute("DELETE FROM content WHERE digest=?", (content_digest(PIN_TEXT.encode()),))
    failed_check = _orchestra(tree, root, "blueprint", "check", "--phase", PIN_PHASE)
    failed_brief = invoke("orchestra", ["brief", PIN_ITEM], tree)
    failed_review = _orchestra(
        tree,
        root,
        "review-brief",
        "--phase",
        PIN_PHASE,
        "--base",
        "main",
        "--phase-head",
        "HEAD",
    )
    failed_repair = _orchestra(tree, root, "repair-brief", "--phase", PIN_PHASE)
    assert failed_check.code != 0
    assert failed_brief.code != 0
    assert failed_review.code != 0
    assert failed_repair.code != 0
    for result in (failed_check, failed_brief, failed_review, failed_repair):
        assert text_pin in result.err
    with pytest.raises(preflight.Refused, match=text_pin):
        preflight.prepare(project, root, PIN_PHASE)
    with pytest.raises(ValueError, match=text_pin):
        detect_contract_deviations(tree, project.records(), PIN_PHASE, (), project=project)

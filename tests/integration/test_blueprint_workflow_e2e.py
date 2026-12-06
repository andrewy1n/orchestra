"""Compile one blueprint, build, repair, land Ready and Draft, then close."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from interfaces.interfaces_support import Result, invoke

from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.canon.validation import ValidationError
from orchestra.score.planning.blueprint import (
    BLUEPRINT_DOMAINS,
    compute_contract_sha256,
    contract_requirements,
    read_blueprint,
)
from orchestra.tools.github import GitHubGh
from orchestra.tools.testing import ScriptedRun, scripted

EFFORT = "p53"
READY = "p53-ready"
DRAFT = "p53-draft"
ITEM = "build-workflow"
CONTRACT = "R1: The workflow lands through the CLI."
READY_URL = "https://github.com/o/r/pull/7"
DRAFT_URL = "https://github.com/o/r/pull/8"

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
    digest = compute_contract_sha256(body_sections(body)["Contract"])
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
            "contract_sha256": digest,
        },
        body,
    )
    return digest


def _record_gate(project: Project, phase: str, revision: str) -> None:
    create(
        project,
        "tuner:check-run",
        f"{phase}-tests",
        {
            "phase": "p",
            "criterion_id": f"{phase}-tests",
            "check": "tests",
            "revision": revision,
            "result": "pass",
            "effort": EFFORT,
            "method": "check",
            "signed_by": "",
            "runner": "orchestra",
        },
    )
    create(
        project,
        "tuner:check-run",
        f"{phase}-review",
        {
            "phase": "p",
            "criterion_id": f"{phase}-review",
            "check": "review",
            "revision": revision,
            "result": "pass",
            "effort": EFFORT,
            "method": "review",
            "signed_by": "",
            "evidence_kind": "review",
        },
    )
    create(
        project,
        "conductor:proof-packet",
        phase,
        {
            "phase": phase,
            "effort": EFFORT,
            "revision": revision,
            "base": "main",
            "kind": "claims",
        },
        "## Look\n\nAll green.\n\n## Machine\n\n- tests: pass\n\n"
        "## Attention\n\nNone.\n\n## Diff\n\n1 file.\n",
    )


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
    (root / "orchestra.toml").write_text(POLICY, encoding="utf-8")
    _git(root, "add", "orchestra.toml")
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

    item = project.resolve("score:work-item", ITEM)
    assert item["lifecycle_state"] == "in_progress"
    project.update(item["id"], transition="done")
    head = _git(ready_tree, "rev-parse", "HEAD")
    _record_gate(project, READY, head)

    scripts = _ScriptedGh()
    monkeypatch.setattr("orchestra.conductor.landing.github_pr.GitHubGh", scripts)
    ready_run = _ready_responses(head)
    scripts.run = ready_run
    ready_land = _json_object(
        _orchestra(
            ready_tree,
            root,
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
    )
    assert ready_land["draft"] is False
    assert ready_land["result"] == "success"
    ready_pull = _object(ready_land["pull_request"])
    assert ready_pull["number"] == 7
    [ready_create] = _create_calls(ready_run)
    assert "--draft" not in ready_create
    ready_landing = _for_phase(project, "conductor:landing", READY)
    assert len(ready_landing) == 1
    assert ready_landing[0]["payload"]["result"] == "success"
    assert ready_landing[0]["payload"]["number"] == 7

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

    artifact = root / ".orchestra" / "artifacts" / READY / "note.txt"
    docs = root / "docs" / "guide.md"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text("note\n", encoding="utf-8")
    docs.parent.mkdir(parents=True, exist_ok=True)
    docs.write_text("guide\n", encoding="utf-8")
    assert artifact.is_file()

    merged_run = _merged_responses(head)
    scripts.run = merged_run
    closed = _json_object(_orchestra(root, root, "close", "--phase", READY, "--cwd", str(root)))
    assert closed["ready"] is True
    assert closed["phase"] == READY
    assert project.resolve("score:phase", READY)["lifecycle_state"] == "done"
    assert project.resolve("score:phase", DRAFT)["lifecycle_state"] == "planned"
    assert project.list("score:position") == []
    assert not artifact.exists()
    assert not artifact.parent.exists()
    assert docs.read_text(encoding="utf-8") == "guide\n"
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

"""Temporary worlds and in-process entry-point calls for the interface pins."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

from canon_support import create, make_project, seed_effort
from deliver_run_support import PHASE_CHECKS, REVIEW_PASS
from deliver_support import make_world
from quarantine_support import temporary_key

from orchestra import cli
from orchestra.canon.cli import main as canon_main
from orchestra.canon.project import open_store
from orchestra.canon.sections import body_sections
from orchestra.canon.types import JsonObject
from orchestra.cli import main as orchestra_main
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.tuner.evidence.bundle import sign_bundle, write_bundle
from orchestra.tuner.evidence.levels import build_check_run_payload


def _load_root_conftest() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "conftest.py"
    spec = importlib.util.spec_from_file_location("root_conftest", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_ROOT = _load_root_conftest()
build_store: Callable[..., Path] = _ROOT.build_store
run_cli: Callable[..., subprocess.CompletedProcess[str]] = _ROOT.run_cli

EFFORT = "alpha"
PHASE = "p1"
TASK = "a"
PHASE_BODY = (
    "## Problem\n\np\n\n## Requirements\n\nR1: It works.\n\n## Approach\n\na\n\n"
    "## Exit criteria\n\ne\n\n## Landing\n\nbranch: phase/p1\nbase: main\n\n## Outcome\n\n### Deviations\n\nnone\n"
)

EntryPoint = Callable[[list[str] | None], int]
ENTRY_POINTS: dict[str, EntryPoint] = {"orchestra": orchestra_main, "canon": canon_main}


@dataclass(frozen=True)
class Result:
    code: int
    out: str
    err: str


def invoke(tool: str, argv: list[str], cwd: Path, stdin: str = "") -> Result:
    entry = ENTRY_POINTS[tool]
    out, err = io.StringIO(), io.StringIO()
    previous = Path.cwd()
    previous_stdin = sys.stdin
    os.chdir(cwd)
    sys.stdin = io.StringIO(stdin)
    code: int
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = entry(argv)
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
    finally:
        sys.stdin = previous_stdin
        os.chdir(previous)
    return Result(code, out.getvalue(), err.getvalue())


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


NIGHTLY_CONFIG = (
    '\n[checks.ok]\nkind = "static"\ncommand = "true"\n\n'
    '[levels.nightly]\ntrigger = "schedule"\narea = "levels"\nbudget = 60\nchecks = ["ok"]\n\n'
    '[levels.merged]\ntrigger = "post-merge"\narea = "levels"\nbudget = 60\nchecks = ["ok"]\n\n'
    '[levels.closing]\ntrigger = "task-close"\nbudget = 60\nchecks = ["ok"]\n'
)


def seed_tune_runs(root: Path) -> None:
    config = root / "orchestra.toml"
    config.write_text(config.read_text(encoding="utf-8") + NIGHTLY_CONFIG, encoding="utf-8")
    project = open_store(root)
    for revision in ("a" * 40, "b" * 40):
        payload = build_check_run_payload(
            subject="nightly",
            check="ok",
            kind="static",
            trigger="schedule",
            levels=("nightly",),
            revision=revision,
            result="pass",
            effort="",
            phase="nightly",
            duration_s=1.0,
            attempts=2,
            flaky=True,
        )
        create(project, "tuner:check-run", "nightly", payload)


def seed_signed_bundle(root: Path, bundle: Path) -> None:
    key = temporary_key(root / "keys")
    kind, blob = key.with_suffix(".pub").read_text(encoding="utf-8").split()[:2]
    signers = root / ".tuner" / "allowed_signers"
    signers.parent.mkdir(parents=True, exist_ok=True)
    signers.write_text(f'ci namespaces="tuner-check" {kind} {blob}\n', encoding="utf-8")
    config = root / "orchestra.toml"
    config.write_text(config.read_text(encoding="utf-8") + NIGHTLY_CONFIG, encoding="utf-8")
    _git(root, "add", "-f", str(signers), str(config))
    _git(root, "commit", "-qm", "signers")
    create(open_store(root), "composer:area", "levels", {"title": "Levels"})
    head = _git(root, "rev-parse", "HEAD")
    create(
        open_store(root),
        "conductor:landing",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "number": 1,
            "url": "https://github.com/o/r/pull/1",
            "head_sha": head,
            "result": "success",
        },
    )
    earlier = build_check_run_payload(
        subject=PHASE,
        check="ok",
        kind="static",
        trigger="task-close",
        levels=("closing",),
        revision=head,
        result="pass",
        effort=EFFORT,
        phase=PHASE,
    )
    create(open_store(root), "tuner:check-run", PHASE, earlier)
    payload = build_check_run_payload(
        subject="merged",
        check="ok",
        kind="static",
        trigger="post-merge",
        levels=("merged",),
        revision=head,
        result="fail",
        effort="",
        phase="merged",
    )
    write_bundle(bundle, sign_bundle([payload], key))


def build_world(root: Path, *, wave_started: bool = False) -> Path:
    project = make_project(root)
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / "base.txt").write_text("base\n")
    _git(root, "add", "base.txt")
    _git(root, "commit", "-qm", "base")
    _git(root, "branch", "-M", "main")
    seed_effort(project, EFFORT, PHASE)
    phase = project.resolve("score:phase", PHASE)
    raw = phase["payload"]
    assert isinstance(raw, dict)
    title = raw.get("title")
    ordinal = raw.get("ordinal")
    effort = raw.get("effort")
    assert isinstance(title, str) and isinstance(ordinal, int) and isinstance(effort, str)
    phase_payload: JsonObject = {
        "title": title,
        "ordinal": ordinal,
        "effort": effort,
        "weight": "light",
    }
    project.update(phase["id"], payload=phase_payload, body=PHASE_BODY)
    create(
        project,
        "score:work-item",
        TASK,
        {
            "title": "Task a",
            "phase": PHASE,
            "kind": "deliver",
            "assignee": "",
            "effort": EFFORT,
            "executor": "inline",
            "requirements": ["R1"],
        },
        "## Description\n\nR1: It works.\n\n## Approach\n\nDo it.",
    )
    _git(root, "branch", f"phase/{PHASE}", "main")
    (root / ".worktrees").mkdir()
    _git(root, "worktree", "add", "-q", str(root / ".worktrees" / PHASE), f"phase/{PHASE}")
    if wave_started:
        started = invoke("orchestra", ["wave", "start", PHASE], root)
        assert started.code == 0, started.err
        prove_requirement(root)
    return root


def prove_requirement(root: Path) -> None:
    """Record a passing check-run for R1 at the task worktree HEAD."""
    project = open_store(root)
    item = project.resolve("score:work-item", TASK)
    item_payload = item["payload"]
    assert isinstance(item_payload, dict)
    write_root = item_payload.get("write_root")
    tree = Path(write_root) if isinstance(write_root, str) and write_root else root
    head = _git(tree, "rev-parse", "HEAD")
    create(
        project,
        "tuner:check-run",
        f"{PHASE}-r1-{head[:12]}",
        {
            "criterion_id": "R1",
            "revision": head,
            "result": "pass",
            "effort": EFFORT,
            "phase": PHASE,
            "method": "check",
            "signed_by": "",
        },
    )


LAND_POLICY = (
    "[verify.unit]\n"
    'runner = ["true", "{tests}", "{report}"]\n\n[land]\nadapter = "github-pr"\nmerge = "human"\n\n'
    '[merge_evidence]\nadapter = "github-actions"\n\n'
    '[checks.review]\nkind = "review"\nplugin = "review"\ngate = "block"\n\n'
    '[levels.phase]\ntrigger = "phase-verify"\nbudget = 60\nchecks = ["review"]\n'
)
PROOF_PACKET = "## Summary\nl\n\n## Verified (Block)\nm\n\n## Surface (Human Eyes)\nnone\n\n## Advisory\nnone\n\n## Diff\n1 file changed\n"


TASK_POLICY = (
    '[checks.ok]\nkind = "static"\ncommand = "true"\n\n'
    '[levels.task]\ntrigger = "task-close"\nbudget = 60\nchecks = ["ok"]\n'
)
LAND_CHECK_POLICY = (
    '\n[checks.ok]\nkind = "static"\ncommand = "true"\n\n'
    '[levels.land]\ntrigger = "land"\nbudget = 60\nchecks = ["ok"]\n'
)


def _add_blueprint(root: Path) -> None:
    body = "## Contract\n\n- **R1:** It works.\n\n## Implementation Plan\n\nBuild it.\n"
    create(
        open_store(root),
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1"],
            "protected_paths": [],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(body_sections(body)["Contract"]),
        },
        body,
    )


def _commit_policy(tree: Path, policy: str) -> None:
    (tree / "orchestra.toml").write_text(policy)
    _git(tree, "add", "orchestra.toml")
    _git(tree, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-qm", "policy")


def build_blueprint_wave_world(root: Path) -> Path:
    build_world(root)
    _add_blueprint(root)
    runner = '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n\n'
    _commit_policy(root / ".worktrees" / PHASE, runner + TASK_POLICY)
    started = invoke("orchestra", ["wave", "start", PHASE], root)
    assert started.code == 0, started.err
    return root


def build_landing_world(root: Path, *, blueprint: bool = False) -> Path:
    build_world(root)
    if blueprint:
        _add_blueprint(root)
    project = open_store(root)
    tree = root / ".worktrees" / PHASE
    origin = root.parent / f"{root.name}-origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    _git(root, "remote", "add", "origin", str(origin))
    _commit_policy(tree, LAND_POLICY + (LAND_CHECK_POLICY if blueprint else ""))
    head = _git(tree, "rev-parse", "HEAD")
    task = project.resolve("score:work-item", TASK)
    for state in ("in_progress", "done"):
        task = project.update(task["id"], record_type="score:work-item", transition=state)
    create(
        project,
        "tuner:check-run",
        f"{PHASE}-review",
        {
            "criterion_id": f"{PHASE}-review",
            "revision": head,
            "result": "pass",
            "effort": EFFORT,
            "phase": PHASE,
            "method": "review",
            "signed_by": "",
            "evidence_kind": "review",
        },
    )
    if not blueprint:
        create(
            project,
            "conductor:proof-packet",
            PHASE,
            {"phase": PHASE, "effort": EFFORT, "revision": head, "base": "main", "kind": "claims"},
            PROOF_PACKET,
        )
    return root


def build_deliver_world(root: Path) -> Path:
    """A planned phase with an origin and committed Orchestra code."""
    land = '\n[land]\nadapter = "github-pr"\nmerge = "human"\n'
    _, repo = make_world(root, config=PHASE_CHECKS + land)
    shutil.copytree(
        Path(cli.__file__).parent,
        repo / "orchestra",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    with (repo / ".gitignore").open("a", encoding="utf-8") as handle:
        handle.write("__pycache__/\n")
    _git(repo, "add", ".gitignore", "orchestra")
    _git(repo, "commit", "-qm", "Include Orchestra package")
    origin = root / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    _git(repo, "remote", "add", "origin", str(origin))
    return repo


_FAKE_CLAUDE = """#!{python}
import json, pathlib, sys

prompt = sys.stdin.read()
tree = pathlib.Path.cwd()
reply = "done"
if "phase-end reviewer" in prompt:
    reply = {review!r}
elif prompt.startswith("# Write the Outcome"):
    reply = {outcome!r}
elif prompt.startswith("# Repair lane"):
    (tree / "BROKEN").unlink()
else:
    (tree / "a.txt").write_text("a")
    {build}
print(json.dumps({{"type": "result", "is_error": False, "result": reply, "usage": {{}}}}))
"""


def fake_claude(build: str) -> tuple[str, str]:
    """A `claude` executable; `build` is one more statement of a build job."""
    headings = ("Landed", "Deviations", "Provides", "Deferred", "Met exit criteria")
    outcome = "## Outcome\n\n" + "".join(f"### {name}\n\n- none\n\n" for name in headings)
    script = _FAKE_CLAUDE.format(
        python=sys.executable, review=REVIEW_PASS, outcome=outcome, build=build
    )
    return "bin/claude", script


def seed_view_records(root: Path) -> None:
    def create_record(
        record_type: str, subject: str, payload: dict[str, object], body: str
    ) -> None:
        argv = [
            "create",
            "--type",
            record_type,
            "--subject",
            subject,
            "--payload",
            json.dumps(payload),
            "--body",
            body,
        ]
        created = invoke("canon", argv, root)
        assert created.code == 0, created.out

    create_record(
        "score:work-item",
        "b",
        {
            "title": "Task b",
            "phase": PHASE,
            "kind": "deliver",
            "assignee": "",
            "effort": EFFORT,
            "executor": "inline",
            "depends_on": [TASK],
            "requirements": ["R1"],
        },
        "## Description\n\nR1: Second step.\n\n## Approach\n\nDo it later.",
    )
    create_record("composer:area", "dashboard", {"title": "Dashboard"}, "## Scope\n\nThe web UI.")
    create_record(
        "composer:idea", "dark-mode", {"status": "open", "kind": "deliver", "area": "dashboard"}, ""
    )
    create_record("composer:idea", "loose-end", {"status": "open", "kind": "deliver"}, "")
    create_record(
        "composer:idea",
        "shipped-thing",
        {"status": "promoted", "effort": EFFORT},
        "",
    )
    create_record("composer:placement", EFFORT, {"area": "dashboard"}, "")

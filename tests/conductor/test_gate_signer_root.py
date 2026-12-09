from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest
from canon_support import create, make_project
from quarantine_support import PRINCIPAL, signed, temporary_key, trust
from test_land_sequence import FakeGh

from orchestra.canon.project import Project, open_store
from orchestra.canon.types import JsonObject
from orchestra.canon.workspace import Workspace
from orchestra.cli import main
from orchestra.conductor.landing import gate, land
from orchestra.conductor.landing.github_evidence import GitHubActionsAdapter
from orchestra.conductor.landing.merge_evidence import (
    CheckEvidence,
    EvidenceRequest,
    EvidenceSnapshot,
    RequiredCheck,
)
from orchestra.conductor.phases.progress import phase_progress
from orchestra.score.planning.phase import current_phase_model
from orchestra.tools import Git

PHASE = "signer-phase"
EFFORT = "signer-effort"
LINT = "gate-lint"
TYPES = "gate-types"
LINT_TERM = f"check-at-head:{LINT}"
TYPES_TERM = f"check-at-head:{TYPES}"
URL = "https://github.com/owner/repo/pull/7"
REQUIRED = RequiredCheck("test", "42")
PHASE_BODY = "## Problem\n\np\n\n## Approach\n\na\n\n## Exit criteria\n\ne\n"
CATALOG = f"""
[checks.{LINT}]
kind = "dynamic"
command = "true"
gate = "block"

[checks.{TYPES}]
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
checks = ["{LINT}", "{TYPES}", "review"]

[land]
adapter = "github-pr"
merge = "human"

[merge_evidence]
adapter = "github-actions"
"""


@pytest.fixture(autouse=True)
def _isolated_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "CANON_STORE",
        "ORCHESTRA_STORE",
        "ORCHESTRA_SIGNING_KEY",
        "SSH_AUTH_SOCK",
        "SSH_AGENT_PID",
        "SSH_ASKPASS",
        "DISPLAY",
        "WAYLAND_DISPLAY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SSH_ASKPASS_REQUIRE", "never")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))


@dataclass(frozen=True)
class World:
    repo: Path
    elsewhere: Path
    head: str
    trusted_key: Path
    other_key: Path

    def project(self) -> Project:
        return open_store(self.repo)


@pytest.fixture()
def world(tmp_path: Path) -> World:
    repo = tmp_path / "repo"
    make_project(repo)
    git = Git(repo)
    git.text("branch", "-M", "main")
    with (repo / "orchestra.toml").open("a", encoding="utf-8") as config:
        config.write(CATALOG)
    git.text("add", "orchestra.toml")
    git.text("commit", "-qm", "catalog")
    trusted_key = temporary_key(tmp_path / "keys" / "trusted")
    trust(repo, trusted_key)
    head = git.head()
    elsewhere = tmp_path / "elsewhere"
    Git(tmp_path).text("clone", "-q", str(repo), str(elsewhere))
    other = Git(elsewhere)
    other.text("remote", "remove", "origin")
    other.text("config", "user.email", "t@example.com")
    other.text("config", "user.name", "t")
    other_key = temporary_key(tmp_path / "keys" / "other")
    return World(repo, elsewhere, head, trusted_key, other_key)


def _redirect_signers(world: World) -> None:
    trust(world.elsewhere, world.other_key)


def _seed(world: World, *landing: str) -> Project:
    project = world.project()
    create(project, "score:effort", EFFORT, {"goal": "g", "kind": "deliver"})
    section = "\n## Landing\n\n" + "".join(f"- {line}\n" for line in (*landing, "Base: main"))
    create(
        project,
        "score:phase",
        PHASE,
        {"title": PHASE, "ordinal": 1, "effort": EFFORT},
        PHASE_BODY + section,
    )
    for task, dependencies in (("signer-build", []), (f"verify-{PHASE}", ["signer-build"])):
        item = create(
            project,
            "score:work-item",
            task,
            {
                "title": task,
                "phase": PHASE,
                "kind": "deliver",
                "assignee": "",
                "effort": EFFORT,
                "depends_on": dependencies,
            },
        )
        project.update(item["id"], transition="in_progress")
        project.update(item["id"], transition="done")
    project.create(
        record_type="tuner:check-run",
        subject=f"{PHASE}-review",
        payload={
            "phase": "p",
            "criterion_id": f"{PHASE}-review",
            "effort": EFFORT,
            "revision": world.head,
            "result": "pass",
            "method": "review",
            "signed_by": "",
            "evidence_kind": "review",
        },
    )
    create(
        project,
        "conductor:proof-packet",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "revision": world.head,
            "base": "main",
            "kind": "claims",
        },
        "## Summary\nl\n\n## Verified (Block)\nm\n\n## Surface (Human Eyes)\nnone\n\n## Advisory\nnone\n\n## Diff\n1 file changed\n",
    )
    return project


def _quarantine(world: World, check: str, key: Path) -> None:
    payload: JsonObject = {
        "check": check,
        "reason": "upstream outage",
        "approver": PRINCIPAL,
        "expires": "2999-01-01",
        "signed_by": PRINCIPAL,
    }
    create(world.project(), "tuner:quarantine", check, signed(payload, key))


def _missing(world: World, head_worktree: Path | None = None) -> set[str]:
    terms = gate.gate_terms(world.project(), PHASE, head_worktree=head_worktree)
    return {term.name for term in gate.missing_terms(terms)}


def _redirected(world: World, line: str = "") -> None:
    _redirect_signers(world)
    _seed(world, line or f"Repo: `{world.elsewhere}`")
    _quarantine(world, LINT, world.other_key)


@pytest.mark.parametrize("spelling", ["absolute", "relative"])
def test_redirected_landing_repo_never_replaces_the_trusted_signers_of_gate_terms(
    world: World, spelling: str
) -> None:
    path = str(world.elsewhere) if spelling == "absolute" else "../elsewhere"
    _redirected(world, f"Repo: `{path}`")

    assert LINT_TERM in _missing(world)


def test_redirected_landing_repo_never_replaces_the_trusted_signers_of_the_invoked_checkout(
    world: World,
) -> None:
    _redirected(world)

    assert LINT_TERM in _missing(world, world.repo)


@pytest.mark.parametrize("flagged", [True, False], ids=["cwd-flag", "process-cwd"])
def test_redirected_landing_repo_never_replaces_the_trusted_signers_of_the_gate_command(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flagged: bool,
) -> None:
    _redirected(world)
    monkeypatch.chdir(world.repo)
    where = ["--cwd", str(world.repo)] if flagged else []
    capsys.readouterr()

    main(["gate", PHASE, "--json", *where])

    assert LINT_TERM in json.loads(capsys.readouterr().out)["missing"]


def test_redirected_landing_repo_never_replaces_the_trusted_signers_of_land(
    world: World,
) -> None:
    _redirected(world)
    gh = FakeGh(head=world.head)
    refused: tuple[str, ...] = ()

    try:
        land.land_phase(
            Workspace(world.repo),
            PHASE,
            world.repo,
            gh,
            base="main",
            remote="origin",
            poll_interval_s=1,
            timeout_s=10,
        )
    except land.LandGateError as error:
        refused = error.lines

    assert any(line.startswith(f"missing {LINT_TERM}") for line in refused)
    assert gh.pushed == []


def _phase_tree(world: World) -> Path:
    tree = world.elsewhere / ".worktrees" / PHASE
    Git(world.elsewhere).text("worktree", "add", "-q", "--detach", str(tree), world.head)
    return tree


def _refresh(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> list[str]:
    create(
        world.project(),
        "conductor:landing",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "number": 7,
            "url": URL,
            "head_sha": world.head,
            "result": "success",
        },
    )

    def read(_self: GitHubActionsAdapter, request: EvidenceRequest) -> EvidenceSnapshot:
        passed = CheckEvidence(REQUIRED, "pass", world.head, URL)
        return EvidenceSnapshot(world.head, (REQUIRED,), (passed,))

    monkeypatch.setattr(GitHubActionsAdapter, "read", read)
    capsys.readouterr()
    main(["merge-evidence", "--phase", PHASE, "--cwd", str(world.repo)])
    blockers: list[str] = json.loads(capsys.readouterr().out)["blockers"]
    return blockers


@pytest.mark.parametrize("line", ["Repo", "Worktree"])
def test_redirected_landing_line_never_replaces_the_trusted_signers_of_merge_evidence(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    line: str,
) -> None:
    tree = _phase_tree(world)
    target = world.elsewhere if line == "Repo" else tree
    _redirected(world, f"{line}: `{target}`")

    blockers = _refresh(world, monkeypatch, capsys)

    assert any(item.startswith(f"missing {LINT_TERM}") for item in blockers)


def test_redirected_landing_repo_never_replaces_the_trusted_signers_of_phase_progress(
    world: World,
) -> None:
    _redirected(world)
    project = world.project()
    records = project.records()
    phase = current_phase_model(PHASE, records)
    assert phase is not None

    facts = phase_progress.verify_facts(project, records, phase)

    assert any(line.startswith(f"missing {LINT_TERM}") for line in facts.gate_missing)


def test_redirected_landing_repo_applies_no_quarantine_even_when_it_lists_the_trusted_signer(
    world: World,
) -> None:
    _seed(world, f"Repo: `{world.elsewhere}`")
    _quarantine(world, LINT, world.trusted_key)

    assert LINT_TERM in _missing(world)


@pytest.mark.parametrize("line", ["absent", "explicit", "relative"])
def test_trusted_repo_quarantine_still_takes_effect_without_a_redirect(
    world: World, line: str
) -> None:
    lines = {"absent": (), "explicit": (f"Repo: `{world.repo}`",), "relative": ("Repo: `.`",)}
    _redirect_signers(world)
    _seed(world, *lines[line])
    _quarantine(world, LINT, world.trusted_key)
    _quarantine(world, TYPES, world.other_key)

    for head_worktree in (None, world.repo):
        missing = _missing(world, head_worktree)
        assert LINT_TERM not in missing
        assert TYPES_TERM in missing


def test_trusted_repo_quarantine_reaches_merge_evidence_past_a_redirected_worktree(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tree = _phase_tree(world)
    _redirect_signers(world)
    _seed(world, f"Worktree: `{tree}`")
    _quarantine(world, LINT, world.trusted_key)

    blockers = _refresh(world, monkeypatch, capsys)

    assert not any(LINT_TERM in item for item in blockers)
    assert any(item.startswith(f"missing {TYPES_TERM}") for item in blockers)

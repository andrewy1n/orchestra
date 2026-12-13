"""A temporary repo and store that hold one planned phase."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

from canon_support import create, make_project

from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.score.planning.blueprint import compute_contract_sha256

PHASE = "ph"
EFFORT = "ef"
LANDING = "## Landing\n\nbranch: phase/ph\nbase: main\n"
PHASE_BODY = "## Problem\n\np\n\n## Approach\n\na\n\n## Exit criteria\n\ne"
BLUEPRINT_BODY = """## Contract

### Requirements

- **R1:** It works.

### Proof intent

- R1: a test

### Non-goals

- none

## Implementation Plan

### Touchpoints

- base.txt

### Local decisions

- none

### Risks and open questions

- none

## Architecture Updates

none
"""


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def add_item(
    project: Project,
    slug: str,
    depends_on: Sequence[str] = (),
    executor: str = "inline",
    routing: Mapping[str, str | list[str]] | None = None,
) -> None:
    create(
        project,
        "score:work-item",
        slug,
        {
            "title": slug,
            "phase": PHASE,
            "effort": EFFORT,
            "kind": "deliver",
            "assignee": "",
            "executor": executor,
            "requirements": ["R1"],
            "depends_on": list(depends_on),
            **(routing or {}),
        },
        f"## Description\n\nDo {slug}.\n\n## Approach\n\nJust {slug}.",
    )


def add_blueprint(project: Project, body: str = BLUEPRINT_BODY) -> None:
    create(
        project,
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1"],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(body_sections(body)["Contract"]),
        },
        body,
    )


def make_world(
    tmp_path: Path,
    *,
    items: Mapping[str, Sequence[str]] | None = None,
    blueprint: bool = True,
    landing: bool = True,
    config: str = "",
) -> tuple[Project, Path]:
    """Return a store and its repo; `items` maps each work item to its dependencies."""
    repo = tmp_path / "repo"
    project = make_project(repo)
    with (repo / "orchestra.toml").open("a", encoding="utf-8") as handle:
        handle.write(config)
    (repo / "base.txt").write_text("base\n")
    (repo / ".gitignore").write_text(".worktrees/\n.canon/*.db*\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "branch", "-M", "main")
    create(project, "score:effort", EFFORT, {"goal": "g", "kind": "deliver"})
    create(
        project,
        "score:phase",
        PHASE,
        {"title": "Ph", "ordinal": 1, "effort": EFFORT},
        f"{PHASE_BODY}\n\n{LANDING}" if landing else PHASE_BODY,
    )
    for slug, depends_on in ({"a": ()} if items is None else items).items():
        add_item(project, slug, depends_on)
    if blueprint:
        add_blueprint(project)
    return project, repo

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from canon_support import create, make_project
from conftest import git
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.tools.github import GitHubPullRequest
from orchestra.views.read.pull_requests import PullRequestListing

EFFORT = "alpha"
PHASE = "p1"
PAGE = "design/page.html"
NOTES = "design/notes.md"
UNLISTED = "design/unlisted.md"
ESCAPE = "../escape.md"
CONTRACT = """\
## Contract

### Requirements

- **R1:** One.

### Proof intent

- R1: A test.

## Implementation Plan

Build.
"""
PHASE_BODY = "## Problem\n\nP\n\n## Approach\n\nA\n\n## Exit criteria\n\nE\n"
CSP = (
    "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
    "style-src 'unsafe-inline'; img-src data:"
)


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    root = project.project_root
    git(root, "branch", "-M", "main")
    git(root, "worktree", "add", "-q", "-b", f"phase/{PHASE}", str(_worktree(project)))
    create(project, "score:effort", EFFORT, {"goal": "Ship", "kind": "deliver"})
    return project


def _worktree(project: Project) -> Path:
    return project.project_root / ".worktrees" / PHASE


def _write(root: Path, path: str, text: str) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _publish_to_main(project: Project, path: str, text: str) -> None:
    root = project.project_root
    _write(root, path, text)
    git(root, "add", "-f", path)
    git(root, "commit", "-qm", path)


def _plan(
    project: Project,
    *,
    states: tuple[str, ...] = ("in_progress",),
    base: str | None = None,
    extra_artifacts: tuple[str, ...] = (),
    landing: bool = True,
) -> None:
    body = PHASE_BODY
    if landing:
        body += "\n## Landing\n" + (f"\n- Base: `{base}`\n" if base else "")
    record = create(
        project,
        "score:phase",
        PHASE,
        {"title": "P1", "ordinal": 1, "effort": EFFORT},
        body,
    )
    for state in states:
        record = project.update(record["id"], transition=state)
    create(
        project,
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1"],
            "artifacts": [
                PAGE,
                NOTES,
                "/etc/passwd",
                ESCAPE,
                "design/missing.md",
                *extra_artifacts,
            ],
            "protected_paths": [],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(body_sections(CONTRACT)["Contract"]),
        },
        CONTRACT,
    )


def _get(
    project: Project,
    path: str,
    pull_requests: PullRequestListing = (),
    phase: str = PHASE,
) -> httpx.Response:
    client = TestClient(create_app(project, lambda: pull_requests))
    return client.get("/api/artifact", params={"effort": EFFORT, "phase": phase, "path": path})


def test_a_listed_path_returns_its_bytes_and_both_headers(project: Project) -> None:
    _plan(project)
    _write(_worktree(project), PAGE, "<h1>hi</h1>")

    response = _get(project, PAGE)

    assert response.status_code == 200
    assert response.content == b"<h1>hi</h1>"
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert response.headers["content-security-policy"] == CSP
    assert response.headers["x-content-type-options"] == "nosniff"


def test_the_content_type_follows_the_suffix(project: Project) -> None:
    _plan(project)
    _write(_worktree(project), NOTES, "# note\n")

    assert _get(project, NOTES).headers["content-type"] == "text/markdown; charset=utf-8"


def test_an_unlisted_path_returns_404_even_when_the_file_exists(project: Project) -> None:
    _plan(project)
    _write(_worktree(project), UNLISTED, "secret")

    assert _get(project, UNLISTED).status_code == 404


def test_a_listed_absolute_path_returns_404(project: Project) -> None:
    _plan(project)

    assert _get(project, "/etc/passwd").status_code == 404


def test_a_listed_parent_path_returns_404_when_the_file_exists(project: Project) -> None:
    _plan(project)
    _write(_worktree(project).parent, "escape.md", "outside")

    assert _get(project, ESCAPE).status_code == 404


def test_a_listed_path_with_no_file_returns_404(project: Project) -> None:
    _plan(project)

    assert _get(project, "design/missing.md").status_code == 404


def test_a_phase_without_a_blueprint_returns_404(project: Project) -> None:
    _write(_worktree(project), PAGE, "x")

    assert _get(project, PAGE).status_code == 404


def test_a_done_phase_reads_from_main(project: Project) -> None:
    _plan(project, states=("in_progress", "done"))
    _publish_to_main(project, PAGE, "from main")
    _write(_worktree(project), PAGE, "from worktree")

    response = _get(project, PAGE)

    assert response.status_code == 200
    assert response.content == b"from main"
    assert response.headers["content-security-policy"] == CSP


def test_a_done_phase_does_not_read_a_file_that_only_the_worktree_has(project: Project) -> None:
    _plan(project, states=("in_progress", "done"))
    _write(_worktree(project), PAGE, "from worktree")

    assert _get(project, PAGE).status_code == 404


def test_an_open_phase_reads_from_its_worktree(project: Project) -> None:
    _plan(project)
    _publish_to_main(project, PAGE, "from main")
    _write(_worktree(project), PAGE, "from worktree")

    assert _get(project, PAGE).content == b"from worktree"


def test_a_phase_with_a_merged_pull_request_reads_from_main(project: Project) -> None:
    _plan(project)
    _publish_to_main(project, PAGE, "from main")
    _write(_worktree(project), PAGE, "from worktree")
    create(
        project,
        "conductor:landing",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "number": 7,
            "url": "https://github.com/o/r/pull/7",
            "head_sha": "abc",
            "result": "success",
        },
    )
    merged = GitHubPullRequest(
        7,
        "https://github.com/o/r/pull/7",
        "MERGED",
        False,
        datetime(2026, 1, 1, tzinfo=timezone.utc),
        f"phase/{PHASE}",
        "abc",
    )

    assert _get(project, PAGE, (merged,)).content == b"from main"


def test_the_requirement_endpoint_is_gone(project: Project) -> None:
    _plan(project)

    response = TestClient(create_app(project)).get(
        "/api/requirement", params={"effort": EFFORT, "phase": PHASE, "id": "R1"}
    )

    assert response.status_code == 404


def test_the_openapi_schema_drops_the_requirement_and_decision_log_models(
    project: Project,
) -> None:
    document = TestClient(create_app(project)).get("/openapi.json").json()

    assert "/api/artifact" in document["paths"]
    assert "/api/requirement" not in document["paths"]
    assert "RequirementResponse" not in document["components"]["schemas"]
    assert "DecisionLog" not in document["components"]["schemas"]
    phase_properties = document["components"]["schemas"]["PhaseResponse"]["properties"]
    assert "tabs" not in phase_properties
    assert "decisions" not in phase_properties


def _merged_listing() -> PullRequestListing:
    return (
        GitHubPullRequest(
            7,
            "https://github.com/o/r/pull/7",
            "MERGED",
            False,
            datetime(2026, 1, 1, tzinfo=timezone.utc),
            f"phase/{PHASE}",
            "abc",
        ),
    )


def _record_landing(project: Project) -> None:
    create(
        project,
        "conductor:landing",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "number": 7,
            "url": "https://github.com/o/r/pull/7",
            "head_sha": "abc",
            "result": "success",
        },
    )


def _commit_on_branch(project: Project, branch: str, path: str, text: str) -> str:
    root = project.project_root
    git(root, "checkout", "-q", "-b", branch, "main")
    _write(root, path, text)
    git(root, "add", "-f", path)
    git(root, "commit", "-qm", path)
    sha = git(root, "rev-parse", "HEAD").stdout.strip()
    git(root, "checkout", "-q", "main")
    return sha


def test_a_done_phase_reads_from_its_landing_base_not_main(project: Project) -> None:
    _plan(project, states=("in_progress", "done"), base="develop")
    _publish_to_main(project, PAGE, "from main")
    _commit_on_branch(project, "develop", PAGE, "from develop")

    response = _get(project, PAGE)

    assert response.status_code == 200
    assert response.content == b"from develop"


def test_a_merged_phase_reads_the_remote_base_when_the_local_base_lacks_the_file(
    project: Project,
) -> None:
    _plan(project, base="develop")
    _record_landing(project)
    root = project.project_root
    git(root, "branch", "develop", "main")
    sha = _commit_on_branch(project, "ahead", PAGE, "from remote develop")
    git(root, "update-ref", "refs/remotes/origin/develop", sha)

    response = _get(project, PAGE, _merged_listing())

    assert response.status_code == 200
    assert response.content == b"from remote develop"


def _commit_on(project: Project, branch: str, parent: str, text: str) -> str:
    root = project.project_root
    git(root, "checkout", "-q", "-b", branch, parent)
    _write(root, PAGE, text)
    git(root, "add", "-f", PAGE)
    git(root, "commit", "-qm", text)
    sha = git(root, "rev-parse", "HEAD").stdout.strip()
    git(root, "checkout", "-q", "main")
    return sha


def _landed(project: Project) -> None:
    _plan(project, base="develop")
    _record_landing(project)


def _set_ref(project: Project, ref: str, sha: str) -> None:
    git(project.project_root, "update-ref", ref, sha)


def test_a_merged_phase_reads_origin_base_when_local_base_is_behind(project: Project) -> None:
    _landed(project)
    old = _commit_on(project, "old", "main", "old")
    new = _commit_on(project, "new", old, "new remote")
    _set_ref(project, "refs/heads/develop", old)
    _set_ref(project, "refs/remotes/origin/develop", new)

    response = _get(project, PAGE, _merged_listing())

    assert response.status_code == 200
    assert response.content == b"new remote"


def test_a_merged_phase_reads_local_base_when_it_is_ahead_of_origin(project: Project) -> None:
    _landed(project)
    old = _commit_on(project, "old", "main", "old")
    new = _commit_on(project, "new", old, "new local")
    _set_ref(project, "refs/heads/develop", new)
    _set_ref(project, "refs/remotes/origin/develop", old)

    response = _get(project, PAGE, _merged_listing())

    assert response.status_code == 200
    assert response.content == b"new local"


def test_a_merged_phase_with_diverged_bases_returns_a_diverged_message(project: Project) -> None:
    _landed(project)
    _set_ref(project, "refs/heads/develop", _commit_on(project, "left", "main", "left"))
    _set_ref(project, "refs/remotes/origin/develop", _commit_on(project, "right", "main", "right"))

    response = _get(project, PAGE, _merged_listing())

    assert response.status_code == 404
    assert "local develop and origin/develop have diverged" in response.json()["error"]


def test_a_merged_phase_reads_a_local_only_base(project: Project) -> None:
    _landed(project)
    _set_ref(project, "refs/heads/develop", _commit_on(project, "left", "main", "only local"))

    response = _get(project, PAGE, _merged_listing())

    assert response.status_code == 200
    assert response.content == b"only local"


def test_a_merged_phase_reads_a_remote_only_base(project: Project) -> None:
    _landed(project)
    _set_ref(
        project, "refs/remotes/origin/develop", _commit_on(project, "right", "main", "only remote")
    )

    response = _get(project, PAGE, _merged_listing())

    assert response.status_code == 200
    assert response.content == b"only remote"


def test_a_merged_phase_with_the_file_on_neither_base_returns_a_not_on_base_message(
    project: Project,
) -> None:
    _plan(project, base="develop")
    _record_landing(project)
    git(project.project_root, "branch", "develop", "main")
    _write(_worktree(project), PAGE, "from worktree")

    response = _get(project, PAGE, _merged_listing())

    assert response.status_code == 404
    assert response.json()["error"] == (
        "artifact is not on develop yet; fetch or pull develop in the landing repository"
    )


def test_a_phase_without_a_landing_section_is_not_served(project: Project) -> None:
    _plan(project, landing=False)
    _write(_worktree(project), PAGE, "<h1>hi</h1>")

    response = _get(project, PAGE)

    assert response.status_code == 404
    assert response.json()["error"] == "artifact not found"


def test_the_htm_suffix_is_served_as_html(project: Project) -> None:
    htm = "design/page.htm"
    _plan(project, extra_artifacts=(htm,))
    _write(_worktree(project), htm, "<p>x</p>")

    assert _get(project, htm).headers["content-type"] == "text/html; charset=utf-8"

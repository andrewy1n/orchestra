from __future__ import annotations

import io
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from canon_support import create
from deliver_run_support import Call, FakeRunner
from deliver_support import EFFORT, PHASE, PHASE_BODY, git, make_world

from orchestra.canon.project import Project
from orchestra.conductor.landing.landing import update_milestone_branch
from orchestra.score.lookups import live_work_items
from orchestra.score.planning.blueprint import current_blueprint_record
from orchestra.stage import plan_write
from tests.stage.test_plan_write import PASS, reply

MILESTONE = "milestone/launch"
SIBLING = "sibling"
REQUIRED = "required"


def outline(slug: str, base: str) -> str:
    return (
        f"{PHASE_BODY}\n\n## Requires\n\nnone\n\n## Provides\n\nnone\n\n"
        f"## Landing\n\nbranch: phase/{slug}\nbase: {base}\n"
    )


def world(
    tmp_path: Path,
    *,
    base: str = MILESTONE,
    required: bool = False,
) -> tuple[Project, Path, Path]:
    project, repo = make_world(
        tmp_path,
        items={},
        blueprint=False,
        config=(
            '\n[verify.test-impacted]\nbase = "main"\nmax_map_age_days = 14\n'
            'batches = [["tests/old"]]\n[ci.workflows]\nschedule = ".github/workflows/schedule.yml"\n'
        ),
    )
    (repo / "module.py").write_text("pass\n")
    (repo / "dep.txt").write_text("dep\n")
    tests = repo / "tests" / "old"
    tests.mkdir(parents=True)
    (tests / "test_module.py").write_text("pass\n")
    create(
        project,
        "score:milestone",
        "m",
        {"title": "M", "ordinal": 1, "effort": EFFORT},
        "## Goal\n\nShip the milestone.\n\n## Exit criteria\n\n- It ships.",
    )
    create(
        project,
        "score:milestone",
        "other",
        {"title": "Other", "ordinal": 2, "effort": EFFORT},
        "## Goal\n\nShip another milestone.\n\n## Exit criteria\n\n- It ships.",
    )
    phase = project.resolve("score:phase", PHASE)
    project.update(
        phase["id"],
        payload={**phase["payload"], "milestone": "m"},
        body=outline(PHASE, base),
    )
    create(
        project,
        "score:phase",
        SIBLING,
        {"title": "Sibling", "ordinal": 2, "effort": EFFORT, "milestone": "m"},
        outline(SIBLING, base),
    )
    if required:
        record = create(
            project,
            "score:phase",
            REQUIRED,
            {"title": "Required", "ordinal": 0, "effort": EFFORT, "milestone": "m"},
            outline(REQUIRED, base).replace("## Provides\n\nnone", "## Provides\n\nAPI"),
        )
        project.update(record["id"], transition="in_progress")
        project.update(record["id"], transition="done")
        phase = project.resolve("score:phase", PHASE)
        project.update(
            phase["id"],
            body=(phase.get("body") or "").replace(
                "## Requires\n\nnone", f"## Requires\n\n- `{REQUIRED}`: API"
            ),
        )
    git(repo, "add", "module.py", "dep.txt", "tests/old/test_module.py")
    git(repo, "commit", "-qm", "Add module, dependent and test")
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "origin", "main")
    if base != "main":
        git(repo, "push", "-q", "origin", f"main:refs/heads/{base}")
    return project, repo, origin


def run(
    project: Project,
    repo: Path,
    runner: FakeRunner,
    slug: str = PHASE,
) -> plan_write.PlanResult:
    return plan_write.run(
        project,
        repo,
        slug,
        stream=io.StringIO(),
        adapter_for=lambda spec: runner,
    )


def scripted(*answers: str) -> FakeRunner:
    remaining = iter(answers)
    return FakeRunner(lambda call: next(remaining))


def advance_origin(
    repo: Path,
    origin: Path,
    branch: str,
    changes: Mapping[str, str | None],
    tmp_path: Path,
) -> str:
    tree = tmp_path / f"advance-{uuid.uuid4().hex}"
    git(repo, "worktree", "add", "--detach", "-q", str(tree), branch)
    try:
        for name, text in changes.items():
            target = tree / name
            if text is None:
                target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
        git(tree, "add", "-A", "--", *changes)
        git(tree, "commit", "-qm", "Move base")
        commit = git(tree, "rev-parse", "HEAD")
    finally:
        git(repo, "worktree", "remove", "--force", str(tree))
    git(repo, "push", "-q", "origin", f"{commit}:refs/heads/{branch}")
    return commit


def mutate_during_plan(
    project: Project,
    mutate: Callable[[], None],
    *,
    answer: str | None = None,
) -> FakeRunner:
    fired = False

    def respond(call: Call) -> str:
        nonlocal fired
        if call.role == "review":
            return PASS
        if not fired:
            fired = True
            mutate()
        return answer if answer is not None else reply()

    return FakeRunner(respond)


def base_reply() -> str:
    return (
        reply()
        .replace("### Dependents\n\n- none", "### Dependents\n\n- `dep.txt`")
        .replace(
            '"touches": ["module.py", "tests/old/test_new.py"]',
            '"touches": ["touched.py"]',
        )
    )


@pytest.mark.parametrize(
    ("change", "planned"),
    [
        ("lifecycle", True),
        ("outcome", True),
        ("problem", True),
        ("approach", True),
        ("provides", False),
        ("exit-criteria", False),
        ("title", False),
        ("ordinal", False),
        ("milestone", False),
        ("new-phase", False),
        ("architecture", False),
    ],
)
def test_sibling_changes_keep_the_plan_only_for_plan_text_and_state(
    tmp_path: Path, change: str, planned: bool
) -> None:
    project, repo, _ = world(tmp_path)

    def mutate() -> None:
        sibling = project.resolve("score:phase", SIBLING)
        body = sibling.get("body") or ""
        payload = sibling["payload"]
        if change == "lifecycle":
            project.update(sibling["id"], transition="in_progress")
        if change == "outcome":
            project.supersede(sibling["id"], body=body + "\n\n## Outcome\n\n### Landed\n\n- one")
        if change == "problem":
            project.supersede(
                sibling["id"], body=body.replace("## Problem\n\np", "## Problem\n\nnew")
            )
        if change == "approach":
            project.supersede(
                sibling["id"], body=body.replace("## Approach\n\na", "## Approach\n\nnew")
            )
        if change == "provides":
            project.supersede(
                sibling["id"], body=body.replace("## Provides\n\nnone", "## Provides\n\nAPI")
            )
        if change == "exit-criteria":
            project.supersede(
                sibling["id"],
                body=body.replace("## Exit criteria\n\ne", "## Exit criteria\n\nchanged"),
            )
        if change == "title":
            project.update(sibling["id"], payload={**payload, "title": "Renamed"})
        if change == "ordinal":
            project.update(sibling["id"], payload={**payload, "ordinal": 9})
        if change == "milestone":
            project.update(sibling["id"], payload={**payload, "milestone": "other"})
        if change == "new-phase":
            create(
                project,
                "score:phase",
                "new",
                {"title": "New", "ordinal": 3, "effort": EFFORT, "milestone": "m"},
                outline("new", MILESTONE),
            )
        if change == "architecture":
            create(
                project,
                "composer:component",
                "catalog",
                {"area": "general"},
                "## Responsibility\n\nCatalog",
            )

    outcome = run(project, repo, mutate_during_plan(project, mutate))
    if planned:
        assert outcome.result == "planned", (
            outcome.fields.get("reason"),
            outcome.fields.get("detail"),
        )
        assert current_blueprint_record(project.records(), PHASE) is not None
    else:
        assert outcome.fields["reason"] == "records-changed"
        assert current_blueprint_record(project.records(), PHASE) is None
        assert not live_work_items(PHASE, project.records())


def test_a_changed_required_phase_discards_the_plan(tmp_path: Path) -> None:
    project, repo, _ = world(tmp_path, required=True)

    def mutate() -> None:
        required = project.resolve("score:phase", REQUIRED)
        project.supersede(
            required["id"],
            body=(required.get("body") or "") + "\n\n## Outcome\n\n### Landed\n\n- one",
        )

    outcome = run(project, repo, mutate_during_plan(project, mutate))
    assert outcome.fields["reason"] == "records-changed", outcome
    assert current_blueprint_record(project.records(), PHASE) is None


@pytest.mark.parametrize(
    ("change", "planned"),
    [
        ("unrelated", True),
        ("touchpoint", False),
        ("dependent", False),
        ("proof", False),
        ("item-touch", False),
        ("non-descendant", False),
        ("blueprint", False),
    ],
)
def test_a_milestone_base_move_is_accepted_only_when_unplanned(
    tmp_path: Path, change: str, planned: bool
) -> None:
    project, repo, origin = world(tmp_path)
    expected: list[str] = []

    def mutate() -> None:
        branch = MILESTONE
        if change == "non-descendant":
            parent = git(repo, "rev-parse", f"{branch}^")
            tree = git(repo, "rev-parse", f"{branch}^{{tree}}")
            commit = git(
                repo,
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.com",
                "commit-tree",
                tree,
                "-p",
                parent,
                "-m",
                "Rewrite base",
            )
            git(repo, "update-ref", f"refs/heads/{branch}", commit)
        else:
            files: Mapping[str, str | None] = {
                "unrelated": {"other.txt": "other\n"},
                "touchpoint": {"module.py": "changed\n"},
                "dependent": {"dep.txt": "changed\n"},
                "proof": {"tests/old/test_module.py": "changed\n"},
                "item-touch": {"touched.py": "new\n"},
                "blueprint": {
                    "orchestra.toml": (repo / "orchestra.toml")
                    .read_text()
                    .replace('[["tests/old"]]', '[["tests/other"]]')
                },
            }[change]
            expected.append(advance_origin(repo, origin, branch, files, tmp_path))
        if change != "non-descendant":
            assert update_milestone_branch(repo, branch) is None

    runner = mutate_during_plan(project, mutate, answer=base_reply())
    outcome = run(project, repo, runner)
    if planned:
        assert outcome.result == "planned", outcome
        assert outcome.fields["revision"] == expected[0]
        assert current_blueprint_record(project.records(), PHASE) is not None
    else:
        assert outcome.fields["reason"] == "records-changed", outcome
        if change == "blueprint":
            assert "blueprint check failed at base" in str(outcome.fields["detail"])
        assert current_blueprint_record(project.records(), PHASE) is None


def test_a_move_of_main_discards_the_plan(tmp_path: Path) -> None:
    project, repo, _ = world(tmp_path, base="main")

    def mutate() -> None:
        git(repo, "commit", "--allow-empty", "-qm", "Move main")

    outcome = run(project, repo, mutate_during_plan(project, mutate, answer=base_reply()))
    assert outcome.fields["reason"] == "records-changed", outcome
    assert current_blueprint_record(project.records(), PHASE) is None


def test_a_sibling_plan_written_during_the_first_job_keeps_the_first_plan(
    tmp_path: Path,
) -> None:
    project, repo, _ = world(tmp_path)
    nested: list[plan_write.PlanResult] = []

    def answer(call: Call) -> str:
        if call.role == "review":
            return PASS
        if not nested:
            sibling = project.resolve("score:phase", SIBLING)
            body = (
                (sibling.get("body") or "")
                .replace("## Problem\n\np", "## Problem\n\nSibling plan problem.")
                .replace("## Approach\n\na", "## Approach\n\nSibling plan approach.")
            )
            sibling_reply = reply(outline=body).replace('"slug": "task"', '"slug": "sibling-task"')
            nested.append(run(project, repo, scripted(sibling_reply, PASS), slug=SIBLING))
        return reply()

    outcome = run(project, repo, FakeRunner(answer))
    assert outcome.result == "planned"
    assert [result.result for result in nested] == ["planned"]
    records = project.records()
    assert current_blueprint_record(records, PHASE) is not None
    assert current_blueprint_record(records, SIBLING) is not None
    sibling = project.resolve("score:phase", SIBLING)
    assert "Sibling plan problem." in (sibling.get("body") or "")
    assert "Sibling plan approach." in (sibling.get("body") or "")
    assert (
        len(
            [
                record
                for record in records
                if record["record_type"] == "score:phase" and record["subject"] == SIBLING
            ]
        )
        > 1
    )

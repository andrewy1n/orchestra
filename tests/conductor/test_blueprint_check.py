from __future__ import annotations

import json
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import pytest
from canon_support import PROJECT_CONFIG, create, make_project

from orchestra.canon.content import content_digest
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.conductor.phases.progress.blueprint_check import (
    blueprint_notices,
    blueprint_problems,
)
from orchestra.score.planning.artifact_records import publish
from orchestra.score.planning.artifacts import ArtifactError, compute_blueprint_contract_sha256
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.tools.git import Git
from tests.interfaces.interfaces_support import Result, invoke

EFFORT = "effort"
PHASE = "phase"
BODY = """## Contract

### Requirements

- **R1:** The module returns one.
- **R2:** The module returns two.

### Proof intent

- R1: a unit test.

### Non-goals

- none

## Implementation Plan

### Touchpoints

- module.py

### Local decisions

- none

### Risks and open questions

- none

## Architecture Updates

none
"""
ITEM_BODY = "## Description\n\nBuild it.\n\n## Approach\n\nWrite it.\n"


@pytest.fixture
def project(tmp_path: Path) -> Project:
    built = make_project(tmp_path / "repo")
    create(built, "score:effort", EFFORT, {"goal": "Build the module", "kind": "deliver"})
    create(
        built,
        "score:phase",
        PHASE,
        {"title": "Phase one", "ordinal": 1, "effort": EFFORT, "weight": "light"},
        "## Problem\n\nMissing module.\n\n## Approach\n\nAdd it.\n\n"
        "## Exit criteria\n\nThe module passes its tests.\n\n"
        "## Requirements\n\nR1: The module returns one.\n",
    )
    return built


def _blueprint(
    project: Project,
    body: str = BODY,
    digest: str | None = None,
    version: int | None = 1,
    requirements: tuple[str, ...] = ("R1", "R2"),
    artifacts: tuple[str, ...] = (),
    artifact_pins: tuple[str, ...] = (),
) -> None:
    contract = body_sections(body)["Contract"]
    payload: JsonObject = {
        "phase": PHASE,
        "effort": EFFORT,
        "domain": "general",
        "requirements": list(requirements),
        "protected_paths": [],
        "contract_sha256": digest or compute_contract_sha256(contract),
    }
    if version is not None:
        payload["template_version"] = version
    if artifacts:
        payload["artifacts"] = list(artifacts)
    if artifact_pins:
        payload["artifact_pins"] = list(artifact_pins)
    create(project, "score:blueprint", PHASE, payload, body)


def _item(
    project: Project,
    subject: str = "build",
    body: str = ITEM_BODY,
    drop: str | None = None,
    requirements: tuple[str, ...] = ("R1", "R2"),
    touches: tuple[str, ...] = ("module.py",),
    depends_on: tuple[str, ...] = (),
    size: str | None = None,
    estimate_minutes: int | None = None,
) -> None:
    payload: JsonObject = {
        "title": "Build",
        "assignee": "agent",
        "effort": EFFORT,
        "phase": PHASE,
        "requirements": list(requirements),
        "touches": list(touches),
        "depends_on": list(depends_on),
    }
    if size is not None:
        payload["size"] = size
    if estimate_minutes is not None:
        payload["estimate_minutes"] = estimate_minutes
    if drop is not None:
        del payload[drop]
    create(project, "score:work-item", subject, payload, body)


def _problems(project: Project) -> tuple[str, ...]:
    return blueprint_problems(project.records(), PHASE, project.project_root, project=project)


def _check(project: Project, *options: str) -> Result:
    root = project.project_root
    return invoke(
        "orchestra", ["blueprint", "check", "--phase", PHASE, "--store", str(root), *options], root
    )


def test_a_plan_that_follows_the_template_has_no_problem(project: Project) -> None:
    _blueprint(project)
    _item(project)

    assert _problems(project) == ()


def test_frozen_runner_pools_version_1_body_passes(project: Project) -> None:
    fixture = Path(__file__).with_name("fixtures") / "runner-pools-v1.md"
    requirements = tuple(f"R{number}" for number in range(1, 12))
    _blueprint(project, fixture.read_text(encoding="utf-8"), version=1, requirements=requirements)
    _item(project, requirements=requirements)

    assert _problems(project) == ()


def test_version_1_artifacts_are_relative_to_the_supplied_directory(project: Project) -> None:
    root = project.project_root / "subdir"
    root.mkdir()
    artifact = "plan.md"
    content = b"Decision record\n"
    (root / artifact).write_bytes(content)
    digest = compute_contract_sha256(body_sections(BODY)["Contract"], {artifact: content})
    _blueprint(project, digest=digest, artifacts=(artifact,))
    _item(project)

    assert blueprint_problems(project.records(), PHASE, root) == ()


V2_BODY = """## Contract

### Requirements

- **R1:** The module returns one.
  - Pre: none
  - Post: The module returns 1.
  - On-violation: The module raises.

### Proof intent

- R1: tests.
  - Post: `tests/old/test_module.py` passes.
  - On-violation: `tests/old/test_new.py` checks the raise.

### Non-goals

- none

## Implementation Plan

### Touchpoints

- edit `module.py`
- new `tests/old/test_new.py`

### Dependents

- none

### Local decisions

- none

### Risks

- none

### Open questions

none

## Architecture Updates

none
"""


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


CHECK_CONFIG = (
    '\n[checks.unit]\nkind = "dynamic"\ncommand = "uv run pytest"\n'
    '\n[checks.web]\nkind = "static"\ncommand = "npm test"\n'
    '\n[checks.review]\nkind = "review"\nplugin = "review"\n'
)
REPO_CONFIG = PROJECT_CONFIG + CHECK_CONFIG + '[verify.test-impacted]\nbatches = [["tests/old"]]\n'


def _proof_refusal(span: str, name: str = "Post") -> str:
    return (
        f"blueprint: R1 Proof intent {name}: code spans `{span}` match no proof form; "
        "test path patterns: tests/**/*.py; allowed programs: npm, uv; "
        "a check ID from [checks] is also allowed"
    )


@pytest.fixture
def repo(project: Project) -> Project:
    root = project.project_root
    (root / "orchestra.toml").write_text(REPO_CONFIG, encoding="utf-8")
    (root / "tests" / "old").mkdir(parents=True)
    (root / "tests" / "old" / "test_module.py").write_text("", encoding="utf-8")
    (root / "module.py").write_text("", encoding="utf-8")
    _git(root, "add", "orchestra.toml", "tests", "module.py")
    _git(root, "commit", "-qm", "Add tests")
    _git(root, "update-ref", "refs/heads/main", "HEAD")
    return project


def _v2(project: Project, body: str = V2_BODY) -> None:
    _blueprint(project, body, version=2, requirements=("R1",))
    _item(project, requirements=("R1",))


def test_a_version_2_blueprint_with_all_lines_and_proofs_passes(repo: Project) -> None:
    _v2(repo)

    assert _problems(repo) == ()


def test_version_2_blueprint_without_dependents_names_the_heading(repo: Project) -> None:
    _v2(repo, V2_BODY.replace("### Dependents\n\n- none\n\n", ""))

    assert _problems(repo) == (
        "blueprint: missing section ### Dependents under ## Implementation Plan",
    )


def test_a_missing_on_violation_line_is_named(repo: Project) -> None:
    _v2(repo, V2_BODY.replace("  - On-violation: The module raises.\n", ""))

    assert _problems(repo) == ("blueprint: R1 is missing the On-violation: line",)


def test_post_none_is_named(repo: Project) -> None:
    _v2(repo, V2_BODY.replace("Post: The module returns 1.", "Post: none"))

    assert _problems(repo) == ("blueprint: R1 has Post: none; state a postcondition",)


def test_a_missing_on_violation_proof_is_named(repo: Project) -> None:
    line = "  - On-violation: `tests/old/test_new.py` checks the raise.\n"
    _v2(repo, V2_BODY.replace(line, ""))

    assert _problems(repo) == ("blueprint: R1 Proof intent is missing the On-violation: proof",)


def test_a_proof_that_names_an_absent_test_file_is_named(repo: Project) -> None:
    _v2(repo, V2_BODY.replace("tests/old/test_module.py", "tests/old/test_gone.py"))

    [problem] = _problems(repo)
    assert problem.startswith("blueprint: R1 Proof intent Post: test file tests/old/test_gone.py ")


@pytest.mark.parametrize("word", ["uv", "npm"])
def test_a_proof_that_names_a_command_passes(repo: Project, word: str) -> None:
    _v2(repo, V2_BODY.replace("`tests/old/test_module.py` passes", f"`{word} --help`"))

    assert _problems(repo) == ()


@pytest.mark.parametrize("check_id", ["unit", "review"])
def test_a_proof_that_names_a_check_id_passes(repo: Project, check_id: str) -> None:
    _v2(repo, V2_BODY.replace("`tests/old/test_module.py` passes", f"`{check_id}` passes"))

    assert _problems(repo) == ()


def test_each_configured_program_is_a_proof_command(repo: Project) -> None:
    body = (
        V2_BODY.replace("`tests/old/test_module.py` passes", "`uv run pytest` passes")
        .replace("`tests/old/test_new.py` checks the raise", "`npm --prefix web test` fails")
        .replace("- new `tests/old/test_new.py`\n", "")
    )
    _v2(repo, body)

    assert _problems(repo) == ()


def test_this_repository_config_accepts_uv_and_npm_proof_commands(repo: Project) -> None:
    root = repo.project_root
    repository_config = (Path(__file__).resolve().parents[2] / "orchestra.toml").read_text(
        encoding="utf-8"
    )
    (root / "orchestra.toml").write_text(repository_config, encoding="utf-8")
    body = (
        V2_BODY.replace("`tests/old/test_module.py` passes", "`uv run pytest` passes")
        .replace("`tests/old/test_new.py` checks the raise", "`npm --prefix dashboard test` fails")
        .replace("- new `tests/old/test_new.py`\n", "")
    )
    _v2(repo, body)

    assert _problems(repo) == ()


def test_a_proof_entry_with_no_summary_passes(repo: Project) -> None:
    _v2(repo, V2_BODY.replace("- R1: tests.", "- R1:"))

    assert _problems(repo) == ()


@pytest.mark.parametrize("span", ["README.md", "pytest\t-q"])
def test_a_proof_without_a_reference_is_refused(repo: Project, span: str) -> None:
    _v2(repo, V2_BODY.replace("`tests/old/test_module.py` passes.", f"`{span}`"))

    assert _problems(repo) == (_proof_refusal(span),)


def test_each_node_of_an_absent_test_file_is_named(repo: Project) -> None:
    path = "tests/old/test_gone.py"
    _v2(
        repo,
        V2_BODY.replace(
            "`tests/old/test_module.py` passes.", f"`{path}::test_one` and `{path}::test_two`"
        ),
    )

    first, second = _problems(repo)
    assert first.startswith(f"blueprint: R1 Proof intent Post: test file {path}::test_one ")
    assert second.startswith(f"blueprint: R1 Proof intent Post: test file {path}::test_two ")


def test_an_optional_proof_that_names_an_absent_test_is_refused(repo: Project) -> None:
    _v2(
        repo,
        V2_BODY.replace("On-violation: The module raises.", "On-violation: none").replace(
            "On-violation: `tests/old/test_new.py`", "On-violation: `tests/old/test_gone.py`"
        ),
    )

    [problem] = _problems(repo)
    assert problem.startswith(
        "blueprint: R1 Proof intent On-violation: test file tests/old/test_gone.py "
    )


def test_a_test_file_only_in_the_working_tree_is_absent_at_the_merge_base(repo: Project) -> None:
    (repo.project_root / "tests" / "old" / "test_local.py").write_text("", encoding="utf-8")
    _v2(repo, V2_BODY.replace("tests/old/test_module.py", "tests/old/test_local.py"))

    [problem] = _problems(repo)
    assert "tests/old/test_local.py" in problem


def test_a_listed_word_in_the_contract_gets_its_bad_and_good_pair(repo: Project) -> None:
    _v2(repo, V2_BODY.replace("The module raises.", "The module should raise."))

    assert _problems(repo) == (
        'blueprint: ## Contract uses "should". Bad: "The parser should reject bad input." '
        'Good: "The parser rejects bad input."',
    )


def test_an_open_question_is_named_with_its_first_line(repo: Project) -> None:
    _v2(repo, V2_BODY.replace("### Open questions\n\nnone", "### Open questions\n\n- Which base?"))

    assert _problems(repo) == (
        'blueprint: ### Open questions must be none; first open line: "- Which base?"',
    )


@pytest.mark.parametrize(
    ("heading", "content", "problem"),
    [
        ("Open questions", "none", 'must be none; first open line: ""'),
        ("Dependents", "- none", "must be none or a list of backticked paths"),
    ],
)
def test_an_empty_v2_section_gets_its_content_problem(
    repo: Project, heading: str, content: str, problem: str
) -> None:
    _v2(repo, V2_BODY.replace(f"### {heading}\n\n{content}", f"### {heading}"))

    assert _problems(repo) == (f"blueprint: ### {heading} {problem}",)


def test_a_git_read_failure_is_one_problem_that_names_the_base(repo: Project) -> None:
    _git(repo.project_root, "update-ref", "-d", "refs/heads/main")
    _v2(repo)

    [problem] = _problems(repo)
    assert problem.startswith("blueprint: cannot read repository facts at base 'main': ")


def test_a_config_read_failure_is_one_problem_that_names_the_config_file(repo: Project) -> None:
    (repo.project_root / "orchestra.toml").write_text(PROJECT_CONFIG, encoding="utf-8")
    _v2(repo)

    [problem] = _problems(repo)
    assert problem.startswith(f"blueprint: cannot read {repo.project_root / 'orchestra.toml'}: ")
    assert "batches" in problem


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("missing", "required project config is missing"),
        ("bad-toml", "invalid TOML"),
        ("invalid-test-paths", "verification.test_paths"),
        ("invalid-test-paths-type", "verification.test_paths"),
    ],
)
@pytest.mark.parametrize("version", [2, 3])
@pytest.mark.parametrize("subdirectory", [False, True])
def test_an_unreadable_config_is_one_problem(
    repo: Project, kind: str, expected: str, version: int, subdirectory: bool
) -> None:
    root = repo.project_root
    config = root / "orchestra.toml"
    if kind == "missing":
        config.unlink()
    elif kind == "bad-toml":
        config.write_text("[verify\n", encoding="utf-8")
    elif kind == "invalid-test-paths":
        config.write_text(
            REPO_CONFIG + '\n[verification]\ntest_paths = ["tests/../x.py"]\n', encoding="utf-8"
        )
    else:
        config.write_text(
            REPO_CONFIG + '\n[verification]\ntest_paths = "tests/**/*.py"\n', encoding="utf-8"
        )
    body = V2_BODY if version == 2 else V3_BODY
    _blueprint(repo, body, version=version, requirements=("R1",))
    _item(repo, requirements=("R1",))
    search_root = root
    if subdirectory:
        search_root = root / "sub"
        search_root.mkdir()

    problems = blueprint_problems(repo.records(), PHASE, search_root, project=repo)

    assert len(problems) == 1
    assert problems[0].startswith(f"blueprint: cannot read {root / 'orchestra.toml'}: ")
    assert expected in problems[0]


def test_a_config_problem_keeps_missing_line_touchpoint_and_dependent_problems(
    repo: Project,
) -> None:
    root = repo.project_root
    (root / "orchestra.toml").unlink()
    body = (
        _with("### Dependents\n\n- none", "### Dependents\n\n- `docs/gone.md`")
        .replace("  - Pre: none\n", "")
        .replace("- edit `module.py`", "- edit `gone.py`")
    )
    _blueprint(repo, body, version=2, requirements=("R1",))
    _item(repo, requirements=("R1",))

    problems = _problems(repo)

    config_problems = [
        p for p in problems if p.startswith(f"blueprint: cannot read {root / 'orchestra.toml'}: ")
    ]
    assert len(config_problems) == 1
    assert "blueprint: R1 is missing the Pre: line" in problems
    assert any("edit path is not at merge" in problem for problem in problems)
    assert any("path docs/gone.md is not at merge base" in problem for problem in problems)
    assert not any("Proof intent" in problem for problem in problems)


def test_a_missing_batch_table_still_refuses_a_bad_proof(repo: Project) -> None:
    root = repo.project_root
    (root / "orchestra.toml").write_text(PROJECT_CONFIG, encoding="utf-8")
    body = V2_BODY.replace("`tests/old/test_module.py` passes", "`README.md` passes")
    _v2(repo, body)

    problems = _problems(repo)

    assert any(
        "R1 Proof intent Post: code spans `README.md` match no proof form" in problem
        and "no check runs a command" in problem
        for problem in problems
    )
    assert any(
        problem.startswith(f"blueprint: cannot read {root / 'orchestra.toml'}: ")
        and "batches" in problem
        for problem in problems
    )


def test_a_blueprint_with_no_new_test_file_needs_no_batches(repo: Project) -> None:
    (repo.project_root / "orchestra.toml").write_text(PROJECT_CONFIG, encoding="utf-8")
    _v2(
        repo,
        _with(TOUCHPOINTS, "- edit `module.py`").replace(
            "tests/old/test_new.py", "tests/old/test_module.py"
        ),
    )

    assert _problems(repo) == ()


def test_the_command_reads_the_whole_tree_from_a_subdirectory(repo: Project) -> None:
    _v2(repo)

    passed = _check(repo, "--cwd", str(repo.project_root / "tests" / "old"))

    assert passed.code == 0, passed.out + passed.err
    assert passed.out.splitlines()[0] == f"{PHASE}: blueprint check passes"


def test_a_config_read_failure_still_reports_absent_paths(repo: Project) -> None:
    (repo.project_root / "orchestra.toml").write_text(PROJECT_CONFIG, encoding="utf-8")
    _v2(
        repo,
        _with("### Dependents\n\n- none", "### Dependents\n\n- `docs/gone.md`").replace(
            "- edit `module.py`", "- edit `gone.py`"
        ),
    )

    problems = _problems(repo)
    assert problems[0].startswith(
        f"blueprint: cannot read {repo.project_root / 'orchestra.toml'}: "
    )
    assert "batches" in problems[0]
    assert any("edit path is not at merge" in problem for problem in problems)
    assert any("path docs/gone.md is not at merge base" in problem for problem in problems)


def test_a_phase_without_a_blueprint_is_named(project: Project) -> None:
    assert _problems(project) == ("blueprint: no active score:blueprint for phase 'phase'",)


@pytest.mark.parametrize(
    ("heading", "parent"),
    [
        ("Requirements", "Contract"),
        ("Proof intent", "Contract"),
        ("Non-goals", "Contract"),
        ("Touchpoints", "Implementation Plan"),
        ("Local decisions", "Implementation Plan"),
        ("Risks and open questions", "Implementation Plan"),
    ],
)
def test_each_missing_subsection_is_named(project: Project, heading: str, parent: str) -> None:
    _blueprint(project, BODY.replace(f"### {heading}\n", ""))
    _item(project)

    assert f"blueprint: missing section ### {heading} under ## {parent}" in _problems(project)


def test_an_empty_subsection_is_named(project: Project) -> None:
    _blueprint(project, BODY.replace("- module.py\n", ""))
    _item(project)

    assert _problems(project) == (
        "blueprint: missing section ### Touchpoints under ## Implementation Plan",
    )


@pytest.mark.parametrize("replacement", ["", "## Architecture Updates\n"], ids=["omitted", "empty"])
def test_a_missing_architecture_section_is_named(project: Project, replacement: str) -> None:
    _blueprint(project, BODY.replace("## Architecture Updates\n\nnone\n", replacement))
    _item(project)

    assert _problems(project) == ("blueprint: missing section ## Architecture Updates",)


def test_a_nested_architecture_section_is_refused(project: Project) -> None:
    _blueprint(project, BODY.replace("## Architecture Updates", "### Architecture Updates"))
    _item(project)

    assert _problems(project) == (
        "blueprint: ### Architecture Updates must be a ## section, "
        "not part of ## Implementation Plan",
        "blueprint: missing section ## Architecture Updates",
    )


def test_malformed_architecture_updates_are_refused(project: Project) -> None:
    _blueprint(
        project, BODY.replace("## Architecture Updates\n\nnone", "## Architecture Updates\n\n{")
    )
    _item(project)

    refused = _check(project)

    assert refused.code == 1
    assert "architecture updates are not valid JSON" in refused.err


def test_a_stale_contract_hash_is_named(project: Project) -> None:
    _blueprint(project, digest="sha256:" + "0" * 64)
    _item(project)

    refused = _check(project)

    assert refused.code == 1
    assert "contract_sha256 mismatch" in refused.err


def test_the_command_passes_a_plan_and_writes_no_record(repo: Project) -> None:
    _blueprint(repo)
    _item(repo)
    before = [record["revision"] for record in repo.records()]

    passed = _check(repo)

    assert passed.code == 0, passed.err
    assert passed.out == "phase: blueprint check passes\n"
    assert [record["revision"] for record in repo.records()] == before


@pytest.mark.parametrize("version", [1, 2])
def test_the_command_reports_non_blocking_notices(repo: Project, version: int) -> None:
    root = repo.project_root
    config_path = root / "orchestra.toml"
    config = config_path.read_text(encoding="utf-8")
    config_path.write_text(
        config + '[verification.trust_surface]\npaths = ["mod*.py"]\n', encoding="utf-8"
    )
    _git(root, "add", "orchestra.toml")
    _git(root, "commit", "-qm", "Configure trust surface")
    _git(root, "update-ref", "refs/heads/main", "HEAD")
    config_path.write_text(config, encoding="utf-8")
    body = BODY.replace("- module.py", "- `module.py` (edit)") if version == 1 else V2_BODY
    requirements = ("R1", "R2") if version == 1 else ("R1",)
    _blueprint(repo, body, version=version, requirements=requirements)
    _item(repo, requirements=requirements, size="XL", estimate_minutes=90)

    notices = [
        "trust-surface touchpoint: module.py",
        "estimate-outside-size-band: build: estimate_minutes 90 is outside the XL band 20-40",
    ]
    passed = _check(repo)
    assert passed.code == 0, passed.err
    assert passed.out.splitlines() == [
        "phase: blueprint check passes",
        *(f"phase: notice: {notice}" for notice in notices),
    ]

    passed_json = _check(repo, "--json")
    assert passed_json.code == 0, passed_json.err
    assert json.loads(passed_json.out) == {
        "phase": PHASE,
        "ok": True,
        "problems": [],
        "notices": notices,
    }


def test_a_malformed_record_is_named_in_the_notices_without_refusing_the_check(
    repo: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _blueprint(repo, V2_BODY, version=2, requirements=("R1",))
    _item(repo, requirements=("R1",), size="XL")

    def boom(*_args: object, **_kwargs: object) -> None:
        raise RecordShapeError("rec-other-acceptance", "method", "must be tdd, check or manual")

    monkeypatch.setattr("orchestra.conductor.phases.progress.blueprint_check.analyze_phase", boom)
    notices = blueprint_notices(list(repo.records()), PHASE, repo.project_root)
    assert notices[-1] == (
        "analysis unavailable: record rec-other-acceptance: field method: "
        "must be tdd, check or manual"
    )
    passed = _check(repo)
    assert passed.code == 0, passed.err
    assert passed.out.splitlines()[0] == "phase: blueprint check passes"
    assert "analysis unavailable: record rec-other-acceptance" in passed.out


def test_the_command_names_an_unreadable_trust_surface(repo: Project) -> None:
    _blueprint(repo)
    _item(repo)
    _git(repo.project_root, "update-ref", "-d", "refs/heads/main")

    refused = _check(repo)

    assert refused.code == 1
    assert "cannot read trust surface at base 'main': cannot resolve commit main" in refused.err


def test_a_phase_without_work_items_is_named(project: Project) -> None:
    _blueprint(project)

    assert _problems(project) == ("work items: the phase has none",)


def test_a_missing_work_item_approach_is_named(project: Project) -> None:
    _blueprint(project)
    _item(project, body=ITEM_BODY.replace("## Approach", "## Notes"))

    assert _problems(project) == ("work item build: missing section ## Approach",)


def test_a_missing_depends_on_is_named(project: Project) -> None:
    _blueprint(project)
    _item(project, drop="depends_on")

    assert _problems(project) == ("work item build: missing field depends_on",)


def test_missing_requirements_are_named(project: Project) -> None:
    _blueprint(project)
    _item(project, drop="requirements")

    assert _problems(project) == (
        "work item build: missing field requirements",
        "work items: no work item carries R1",
        "work items: no work item carries R2",
    )


def test_an_unknown_and_an_uncarried_requirement_are_named(project: Project) -> None:
    _blueprint(project)
    _item(project, requirements=("R1", "R9"))

    assert _problems(project) == (
        "work item build: unknown requirement R9",
        "work items: no work item carries R2",
    )


@pytest.mark.parametrize("version", [None, 9, "1", True, 1.0, []])
def test_a_missing_or_unknown_template_version_is_refused(
    project: Project, version: JsonValue
) -> None:
    _blueprint(project)
    _item(project)
    records = project.records()
    blueprint = next(record for record in records if record["record_type"] == "score:blueprint")
    if version is None:
        del blueprint["payload"]["template_version"]
    else:
        blueprint["payload"]["template_version"] = version

    assert blueprint_problems(records, PHASE, project.project_root) == (
        "blueprint: template_version is missing or unknown",
    )


@pytest.mark.parametrize("subject", ["fix-build", "verify-build"])
def test_repair_and_verify_items_are_refused(project: Project, subject: str) -> None:
    _blueprint(project)
    _item(project, subject=subject)

    assert _problems(project) == (
        f"work item {subject}: fix-* and verify-* work items are not allowed",
    )


def _with(old: str, new: str) -> str:
    assert old in V2_BODY
    return V2_BODY.replace(old, new)


TOUCHPOINTS = "- edit `module.py`\n- new `tests/old/test_new.py`"


def _touchpoints(*lines: str) -> str:
    kept = [line for line in lines if "tests/old/test_new.py" not in line]
    return _with(TOUCHPOINTS, "\n".join([*kept, "- new `tests/old/test_new.py`"]))


def test_edit_file_edit_directory_and_new_file_under_existing_directory_pass(repo: Project) -> None:
    _v2(
        repo,
        _touchpoints("- edit `module.py`", "- edit `tests/old/`", "- new `tests/old/test_new.py`"),
    )

    assert _problems(repo) == ()


def test_a_new_directory_parents_a_new_file(repo: Project) -> None:
    _v2(
        repo,
        _touchpoints(
            "- new `tests/pkg/`", "- new `tests/pkg/sub/`", "- new `tests/pkg/sub/mod.py`"
        ),
    )

    assert _problems(repo) == ()


def test_an_edit_path_absent_at_the_merge_base_is_named(repo: Project) -> None:
    _v2(repo, _touchpoints("- edit `gone.py`"))

    [problem] = _problems(repo)
    assert problem.startswith('blueprint: touchpoint "- edit `gone.py`": edit path is not at merge')


def test_a_new_path_that_exists_at_the_merge_base_is_named(repo: Project) -> None:
    _v2(repo, _touchpoints("- new `module.py`"))

    [problem] = _problems(repo)
    assert problem.startswith('blueprint: touchpoint "- new `module.py`": new path already exists')


@pytest.mark.parametrize("kind", ["edit", "new"])
def test_an_explicit_empty_subtree_exists_at_the_merge_base(repo: Project, kind: str) -> None:
    git = Git(repo.project_root)
    empty = git.text("mktree", input="")
    parent = git.text("mktree", input=f"040000 tree {empty}\tempty\n")
    listing = git.text("ls-tree", "HEAD")
    tree = git.text("mktree", input=f"{listing}\n040000 tree {parent}\tpackage\n")
    commit = git.text("commit-tree", tree, "-p", "HEAD", "-m", "Include an empty subtree")
    git.text("update-ref", "HEAD", commit)
    git.text("update-ref", "refs/heads/main", commit)
    _v2(repo, _touchpoints(f"- {kind} `package/empty/`"))

    problems = _problems(repo)
    if kind == "edit":
        assert problems == ()
    else:
        assert len(problems) == 1
        assert problems[0].startswith(
            'blueprint: touchpoint "- new `package/empty/`": new path already exists'
        )


def test_a_new_path_without_a_parent_is_named(repo: Project) -> None:
    _v2(repo, _touchpoints("- new `missing/dir/mod.py`"))

    [problem] = _problems(repo)
    assert "parent missing/dir/ is not at merge base" in problem


def test_a_one_segment_directory_is_named(repo: Project) -> None:
    _v2(repo, _touchpoints("- edit `tests/`"))

    [problem] = _problems(repo)
    assert "an edit directory path needs at least two segments" in problem


def test_a_new_top_level_directory_parents_a_new_file(repo: Project) -> None:
    _v2(repo, _touchpoints("- edit `module.py`", "- new `pkg/`", "- new `pkg/mod.py`"))

    assert _problems(repo) == ()


def test_an_existing_directory_without_a_trailing_slash_is_an_edit_path(repo: Project) -> None:
    _v2(repo, _touchpoints("- edit `module.py`", "- edit `tests/old`"))

    assert _problems(repo) == ()


def test_a_line_that_is_not_edit_or_new_with_a_path_is_named(repo: Project) -> None:
    _v2(repo, _touchpoints("- module.py"))

    assert _problems(repo) == (
        'blueprint: touchpoint "- module.py" must be edit or new, then one backticked path',
    )


def test_a_new_test_file_outside_every_registered_batch_is_named(repo: Project) -> None:
    (repo.project_root / "tests" / "other").mkdir()
    (repo.project_root / "tests" / "other" / "keep.txt").write_text("", encoding="utf-8")
    _git(repo.project_root, "add", "tests")
    _git(repo.project_root, "commit", "-qm", "Add dir")
    _git(repo.project_root, "update-ref", "refs/heads/main", "HEAD")
    _v2(repo, V2_BODY.replace("tests/old/test_new.py", "tests/other/test_x.py"))

    [problem] = _problems(repo)
    assert (
        "new test file is under no directory that [verify.test-impacted].batches names" in problem
    )


def test_an_ignored_directory_does_not_register_a_batch_target(repo: Project) -> None:
    config = repo.project_root / "orchestra.toml"
    batches = [["--ignore", "tests/old", "-q", "tests/old/test_module.py"]]
    config.write_text(
        PROJECT_CONFIG + f"[verify.test-impacted]\nbatches = {json.dumps(batches)}\n",
        encoding="utf-8",
    )
    _v2(repo)

    [problem] = _problems(repo)
    assert (
        "new test file is under no directory that [verify.test-impacted].batches names" in problem
    )


@pytest.mark.parametrize("target", [".", "./"])
def test_a_root_batch_target_covers_a_new_test_file(repo: Project, target: str) -> None:
    config = repo.project_root / "orchestra.toml"
    config.write_text(
        PROJECT_CONFIG + f'[verify.test-impacted]\nbatches = [["{target}"]]\n',
        encoding="utf-8",
    )
    _v2(repo)

    assert _problems(repo) == ()


def test_a_new_directory_with_extra_trailing_slashes_is_named(repo: Project) -> None:
    _v2(repo, _touchpoints("- new `tests/old//`"))

    [problem] = _problems(repo)
    assert "no empty, '.' or '..' segment" in problem


def test_a_batch_target_written_with_a_dot_slash_prefix_registers(repo: Project) -> None:
    config = repo.project_root / "orchestra.toml"
    config.write_text(
        PROJECT_CONFIG + '[verify.test-impacted]\nbatches = [["./tests/old/"]]\n',
        encoding="utf-8",
    )
    _v2(repo)

    assert _problems(repo) == ()


def test_a_missing_base_ref_does_not_skip_the_touchpoint_rules(repo: Project) -> None:
    _git(repo.project_root, "update-ref", "-d", "refs/heads/main")
    _v2(repo, _touchpoints("- module.py"))

    problems = _problems(repo)
    assert problems[0].startswith("blueprint: cannot read repository facts at base 'main': ")
    assert 'blueprint: touchpoint "- module.py" must be edit or new, then one backticked path' in (
        problems
    )


def test_dependents_none_and_existing_paths_pass(repo: Project) -> None:
    _v2(repo, _with("### Dependents\n\n- none", "### Dependents\n\n- `module.py`\n- `tests/old/`"))

    assert _problems(repo) == ()


def test_a_dependent_absent_at_the_merge_base_is_named(repo: Project) -> None:
    _v2(repo, _with("### Dependents\n\n- none", "### Dependents\n\n- `docs/gone.md`"))

    [problem] = _problems(repo)
    assert problem.startswith("blueprint: ### Dependents path docs/gone.md is not at merge base")


def test_trust_surface_notices_keep_trailing_spaces_in_the_path(repo: Project) -> None:
    root = repo.project_root
    path = "notes.md "
    (root / path).write_text("", encoding="utf-8")
    config_path = root / "orchestra.toml"
    config = config_path.read_text(encoding="utf-8")
    config_path.write_text(
        config + f'[verification.trust_surface]\npaths = ["{path}"]\n', encoding="utf-8"
    )
    _git(root, "add", "--", path, "orchestra.toml")
    _git(root, "commit", "-qm", "Add a trust-surface path ending in a space")
    _git(root, "update-ref", "refs/heads/main", "HEAD")
    _v2(repo, _touchpoints(f"- edit `{path}`"))

    notices = blueprint_notices(list(repo.records()), PHASE, repo.project_root)

    assert f"trust-surface touchpoint: {path}" in notices


def test_touchpoint_and_dependent_paths_keep_trailing_spaces(repo: Project) -> None:
    root = repo.project_root
    path = "notes.md "
    (root / path).write_text("", encoding="utf-8")
    _git(root, "add", "--", path)
    _git(root, "commit", "-qm", "Add a path ending in a space")
    _git(root, "update-ref", "refs/heads/main", "HEAD")
    body = _touchpoints(f"- edit `{path}`", "- edit `module.py `")
    _v2(
        repo,
        body.replace("### Dependents\n\n- none", f"### Dependents\n\n- `{path}`\n- `module.py `"),
    )

    touchpoint, dependent = _problems(repo)
    assert touchpoint.startswith('blueprint: touchpoint "- edit `module.py `": edit path is not')
    assert dependent.startswith("blueprint: ### Dependents path module.py  is not at merge base")


def test_free_text_dependents_are_named(repo: Project) -> None:
    _v2(repo, _with("### Dependents\n\n- none", "### Dependents\n\n- the docs"))

    assert _problems(repo) == (
        "blueprint: ### Dependents must be none or a list of backticked paths; "
        'bad line: "- the docs"',
    )


def test_a_malformed_dependent_does_not_hide_a_later_absent_path(repo: Project) -> None:
    _v2(repo, _with("### Dependents\n\n- none", "### Dependents\n\n- the docs\n- `docs/gone.md`"))

    malformed, absent = _problems(repo)
    assert 'bad line: "- the docs"' in malformed
    assert absent.startswith("blueprint: ### Dependents path docs/gone.md is not at merge base")


def _chain(repo: Project, *, linked: bool) -> None:
    _blueprint(repo, V2_BODY, version=2, requirements=("R1",))
    _item(repo, "a", requirements=("R1",), touches=("src/**",))
    _item(repo, "c", requirements=("R1",), touches=("docs/c.md",), depends_on=("a",))
    _item(
        repo,
        "b",
        requirements=("R1",),
        touches=("src/x.py",),
        depends_on=("c",) if linked else (),
    )


def test_overlapping_items_joined_by_a_two_step_chain_pass(repo: Project) -> None:
    _chain(repo, linked=True)

    assert _problems(repo) == ()


def test_overlapping_items_without_a_path_name_both_items_and_the_witness(repo: Project) -> None:
    _chain(repo, linked=False)

    [problem] = _problems(repo)
    assert problem.startswith("work items a and b: touches overlap at 'src/")
    assert problem.endswith("with no depends_on path between them")


def test_an_item_without_touches_is_named(repo: Project) -> None:
    _blueprint(repo, V2_BODY, version=2, requirements=("R1",))
    _item(repo, requirements=("R1",), touches=())

    assert _problems(repo) == ("work item build: touches is empty",)


def test_an_invalid_touches_declaration_is_named(repo: Project) -> None:
    _blueprint(repo, V2_BODY, version=2, requirements=("R1",))
    _item(repo, requirements=("R1",), touches=("/abs.py",))

    [problem] = _problems(repo)
    assert problem.startswith("work item build: invalid touches '/abs.py': ")


def test_native_pins_survive_a_newer_publication_and_ignore_the_checkout(
    project: Project,
) -> None:
    root = project.project_root
    path = root / "design.md"
    pin = publish(project, "design", path, b"# Approved\n")["id"]
    digest = compute_blueprint_contract_sha256(
        root, body_sections(BODY)["Contract"], artifact_pins=[pin], project=project
    )
    _blueprint(project, digest=digest, artifact_pins=(pin,))
    _item(project)
    (root / pin).write_text("# Checkout decoy\n", encoding="utf-8")
    publish(project, "design", path, b"# Newer\n", supersedes=pin)

    assert _problems(project) == ()


def test_unreadable_native_pin_stops_blueprint_check(project: Project) -> None:
    root = project.project_root
    data = b"# Approved\n"
    pin = publish(project, "design", root / "design.md", data)["id"]
    digest = compute_blueprint_contract_sha256(
        root, body_sections(BODY)["Contract"], artifact_pins=[pin], project=project
    )
    _blueprint(project, digest=digest, artifact_pins=(pin,))
    _item(project)
    with closing(sqlite3.connect(project.store_path / "canon.db", isolation_level=None)) as db:
        db.execute("DELETE FROM content WHERE digest=?", (content_digest(data),))

    with pytest.raises(ArtifactError, match=f"artifact revision {pin}"):
        _problems(project)
    checked = _check(project)
    assert checked.code != 0
    assert pin in checked.err
    assert "missing content" in checked.err or "artifact revision" in checked.err


V3_BODY = V2_BODY.replace("### Non-goals", "### Demonstrations\n\nnone\n\n### Non-goals")
_UI_DEMONSTRATIONS = "### Demonstrations\n\n- UI `review`: The Review tab shows the new control\n\n"


def _v3(project: Project, body: str = V3_BODY) -> None:
    _blueprint(project, body, version=3, requirements=("R1",))
    _item(project, requirements=("R1",))


def _tour_config(repo: Project, *, scope: str, tour: bool) -> None:
    config = (
        PROJECT_CONFIG
        + '[verify.test-impacted]\nbatches = [["tests/old"]]\n\n'
        + "[checks.capture]\n"
        + 'kind = "dynamic"\ncommand = "true"\n'
        + f'scope = ["{scope}"]\n\n'
        + "[review.visual]\n"
        + 'check = "capture"\noutput_dir = ".suite/capture"\n'
        + 'dashboard_url = "http://localhost:8765"\n'
    )
    if tour:
        config += '\n[review.tour]\ncommand = "npm run tour"\nguide = "guide.md"\n'
    path = repo.project_root / "orchestra.toml"
    path.write_text(config, encoding="utf-8")
    _git(repo.project_root, "add", "orchestra.toml")
    _git(repo.project_root, "commit", "-qm", "Configure tour")
    _git(repo.project_root, "update-ref", "refs/heads/main", "HEAD")


def test_version_3_blueprint_requires_demonstrations(repo: Project) -> None:
    _blueprint(repo, V2_BODY, version=3, requirements=("R1",))
    _item(repo, requirements=("R1",))

    assert "blueprint: missing section ### Demonstrations under ## Contract" in _problems(repo)


def test_version_3_plain_none_passes_without_tour_config(repo: Project) -> None:
    _v3(repo)

    assert _problems(repo) == ()


def test_version_3_plain_none_in_scope_names_a_touchpoint(repo: Project) -> None:
    _tour_config(repo, scope="module.py", tour=True)
    _v3(repo)

    problems = _problems(repo)
    assert len(problems) == 1
    assert "module.py" in problems[0]
    checked = _check(repo)
    assert checked.code == 1
    assert "module.py" in checked.out + checked.err


def test_version_3_none_reason_passes_in_scope(repo: Project) -> None:
    _tour_config(repo, scope="module.py", tour=True)
    _v3(
        repo,
        V3_BODY.replace("### Demonstrations\n\nnone", "### Demonstrations\n\nnone: no UI change"),
    )

    assert _problems(repo) == ()


def test_version_3_ui_scenarios_pass_with_tour_in_scope(repo: Project) -> None:
    _tour_config(repo, scope="module.py", tour=True)
    _v3(repo, V3_BODY.replace("### Demonstrations\n\nnone", _UI_DEMONSTRATIONS.rstrip()))

    assert _problems(repo) == ()


def test_version_3_ui_scenarios_without_tour_name_the_missing_table(repo: Project) -> None:
    _tour_config(repo, scope="module.py", tour=False)
    _v3(repo, V3_BODY.replace("### Demonstrations\n\nnone", _UI_DEMONSTRATIONS.rstrip()))

    [problem] = _problems(repo)
    assert "review.tour" in problem


def test_version_3_plain_none_passes_with_tour_outside_the_scope(repo: Project) -> None:
    _tour_config(repo, scope="ui/**", tour=True)
    _v3(repo)

    assert _problems(repo) == ()


@pytest.mark.parametrize("version", [1, 2])
def test_version_1_and_2_ignore_the_tour_scope_rule(repo: Project, version: int) -> None:
    _tour_config(repo, scope="module.py", tour=True)
    if version == 1:
        _blueprint(repo, BODY, version=1, requirements=("R1", "R2"))
        _item(repo, requirements=("R1", "R2"))
    else:
        _blueprint(repo, V2_BODY, version=2, requirements=("R1",))
        _item(repo, requirements=("R1",))

    assert _problems(repo) == ()


V4_BODY = V3_BODY.replace("### Non-goals", "### States and failures\n\nnone\n\n### Non-goals")


def _v4(repo: Project, body: str = V4_BODY) -> None:
    _blueprint(repo, body, version=4, requirements=("R1",))
    _item(repo, requirements=("R1",))


def _states(states: str) -> str:
    return V4_BODY.replace(
        "### States and failures\n\nnone", f"### States and failures\n\n{states}"
    )


@pytest.mark.parametrize("states", ["none", "- A cancelled request leaves a partial row."])
def test_version_4_accepts_none_and_a_list_of_failures(repo: Project, states: str) -> None:
    _v4(repo, _states(states) if states != "none" else V4_BODY)

    assert _problems(repo) == ()


def test_version_4_accepts_a_table_with_a_risk_and_an_escaped_pipe(repo: Project) -> None:
    table = "\n".join(
        [
            "```mermaid",
            "flowchart TD",
            "  A --> B",
            "```",
            "",
            "| State | Handling | Proof |",
            "| --- | --- | --- |",
            "| Interrupted | [risk] Resume from the saved point \\| keep the lock: `tests/old/test_module.py` | none |",
            "| Retried | Use the same attempt key | `tests/old/test_module.py` |",
        ]
    )
    _v4(repo, _states(table))

    assert _problems(repo) == ()


def test_version_4_accepts_a_new_touchpoint_as_a_risk_proof(repo: Project) -> None:
    table = "\n".join(
        [
            "| State | Proof |",
            "| --- | --- |",
            "| Invalid | [risk] `tests/old/test_new.py` |",
        ]
    )
    _v4(repo, _states(table))

    assert _problems(repo) == ()


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (V3_BODY, "missing section ### States and failures under ## Contract"),
        (
            V4_BODY.replace("### States and failures\n\nnone", "### States and failures\n"),
            "missing section ### States and failures under ## Contract",
        ),
        (
            _states("Only prose describes the failure."),
            "### States and failures",
        ),
        (
            _states("```mermaid\nflowchart TD\n```"),
            "### States and failures",
        ),
    ],
)
def test_version_4_names_a_missing_empty_or_prose_section(
    repo: Project, body: str, message: str
) -> None:
    _v4(repo, body)

    problems = _problems(repo)

    assert any(message in problem for problem in problems)


@pytest.mark.parametrize(
    ("table", "row_text"),
    [
        ("| State |\n| --- |\n| [risk] Invalid |", "[risk] Invalid"),
        (
            "| State | Proof |\n| [risk] Invalid | `tests/old/test_module.py` |",
            "[risk] Invalid",
        ),
        ("| State | Proof |\n| --- | --- |", "State"),
        (
            "| State | Proof |\n| --- | --- |\n| [risk] Invalid | `tests/old/test_module.py` | extra |",
            "[risk] Invalid",
        ),
        (
            "| State | Proof |\n| --- | --- |\n| [risk] Invalid | |",
            "[risk] Invalid",
        ),
        (
            "| State | Effect |\n| --- | --- |\n| Bad | Returns an error |",
            "Bad",
        ),
        (
            "| State | Proof |\n| --- | --- |\n| [risk] Invalid | no code span here |",
            "[risk] Invalid",
        ),
        (
            "| State | Proof |\n| --- | --- |\n| Invalid | [risk] `tests/old/test_gone.py` |",
            "Invalid",
        ),
    ],
)
def test_version_4_table_problem_names_the_section_and_row(
    repo: Project, table: str, row_text: str
) -> None:
    _v4(repo, _states(table))

    problems = _problems(repo)

    assert any("### States and failures" in problem and row_text in problem for problem in problems)


def test_version_4_reports_a_test_file_absent_at_the_merge_base(repo: Project) -> None:
    table = "\n".join(
        [
            "| State | Proof |",
            "| --- | --- |",
            "| Invalid | [risk] `tests/old/test_gone.py` |",
        ]
    )
    _v4(repo, _states(table))

    problems = _problems(repo)

    assert any("tests/old/test_gone.py" in problem for problem in problems)


@pytest.mark.parametrize("proof", ["`tests/old/test_module.py`", "`unit`", "`uv run pytest -q`"])
def test_version_4_accepts_each_proof_form_in_every_risky_cell(repo: Project, proof: str) -> None:
    _v4(
        repo,
        _states(
            "| State | Cancel | Crash |\n| --- | --- | --- |\n"
            f"| Running | [risk] Stops: {proof} | [risk] Resumes: {proof} |"
        ),
    )

    assert _problems(repo) == ()


@pytest.mark.parametrize(
    "row",
    [
        "| Running | [risk] Stops: `tests/old/test_module.py` | [risk] Resumes |",
        "| `tests/old/test_module.py` | [risk] Resumes | Cannot happen |",
    ],
)
def test_version_4_refuses_a_risky_cell_whose_proof_is_in_another_cell(
    repo: Project, row: str
) -> None:
    _v4(repo, _states(f"| State | Cancel | Crash |\n| --- | --- | --- |\n{row}"))

    (problem,) = _problems(repo)

    assert "### States and failures" in problem
    assert 'risky cell "[risk] Resumes" has no proof' in problem


@pytest.mark.parametrize(("version", "body"), [(2, V2_BODY), (3, V3_BODY)])
def test_versions_1_to_3_keep_their_rules_without_the_version_4_section(
    repo: Project, version: int, body: str
) -> None:
    _blueprint(repo, body, version=version, requirements=("R1",))
    _item(repo, requirements=("R1",))

    assert _problems(repo) == ()


def test_blueprint_check_reports_shape_warnings_with_reasons(repo: Project) -> None:
    phase = repo.resolve("score:phase", PHASE)
    shape = (
        "## Shape\n\n- Risk: first risk\n- Risk: second risk\n- Size: 3500\n- Files: `module.py`"
    )
    repo.update(phase["id"], body=f"{phase.get('body') or ''}\n\n{shape}\n")
    body = V4_BODY.replace(
        "### Local decisions\n\n- none",
        "### Local decisions\n\n- Keep `several-risks`: both risks share one fix",
    )
    _blueprint(repo, body, version=4, requirements=("R1",))
    _item(repo, requirements=("R1",), touches=("module.py",))

    notices = blueprint_notices(list(repo.records()), PHASE, repo.project_root)

    several = next(notice for notice in notices if "several-risks" in notice)
    assert "reason: both risks share one fix" in several
    size = next(notice for notice in notices if "size-outside-target" in notice)
    assert "no reason in ### Local decisions" in size
    checked = _check(repo)
    assert checked.code == 0, checked.err
    assert "several-risks" in checked.out
    assert "size-outside-target" in checked.out


def test_blueprint_check_uses_blueprint_touchpoints_for_shape_warnings(repo: Project) -> None:
    _blueprint(repo, V4_BODY, version=4, requirements=("R1",))
    _item(repo, requirements=("R1",), touches=("module.py",))
    notices = blueprint_notices(list(repo.records()), PHASE, repo.project_root)
    assert not any("files-shared" in notice for notice in notices)

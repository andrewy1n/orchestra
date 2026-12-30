from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort

from orchestra.canon.project import Project
from orchestra.conductor.verification.review.review_brief import build_review_brief
from orchestra.conductor.verification.review.review_round import judge_review
from orchestra.conductor.verification.review.reviewer import (
    parse_recorded_review,
    validate_reviewer_output,
)
from orchestra.config.project_config import (
    ProjectConfigError,
    load_project_config,
    load_review_rules,
)
from orchestra.tools import Git

RULE = '[[rule]]\nname = "keep records"\ndescription = "Keep saved records."\n'
FINDING = """verdict: NEEDS_WORK
findings:
  - task: phase
    kind: repo-rule
    expected: records remain
    observed: records disappear
    severity: major
    blocking: true
    requirement: keep records
    trigger: open a record
    consequence: the record disappears
    locations: records.py:1
integration:
  interfaces: storage
  assumptions: records exist
  invariants: retention
  conflicts:
"""


def _repo(root: Path, table: str | None) -> tuple[Project, str, str]:
    project = make_project(root)
    seed_effort(project, "e", "p1")
    git = Git(root)
    base = git.resolve("HEAD")
    config = root / "orchestra.toml"
    with config.open("a", encoding="utf-8") as stream:
        stream.write('\n[review]\nrules = "rules.toml"\n')
    if table is not None:
        (root / "rules.toml").write_text(table, encoding="utf-8")
    paths = ("orchestra.toml", "rules.toml") if table is not None else ("orchestra.toml",)
    assert git.run("add", *paths).returncode == 0
    assert git.run("commit", "-qm", "Configure review rules").returncode == 0
    head = git.resolve("HEAD")
    assert base is not None and head is not None
    return project, base, head


def _render(project: Project, root: Path, base: str, head: str) -> str:
    return build_review_brief(
        project,
        root,
        base=base,
        phase_head=head,
        phase="p1",
        architecture_context=lambda _records, _paths: ("", frozenset[str]()),
    )


def _record_prior(project: Project, base: str) -> None:
    create(
        project,
        "tuner:check-run",
        "p1-review",
        {
            "criterion_id": "p1-review",
            "check": "review",
            "revision": base,
            "result": "fail",
            "effort": "e",
            "phase": "p1",
            "method": "review",
            "signed_by": "",
        },
        FINDING,
    )


def test_first_and_repeat_briefs_render_repository_rules(tmp_path: Path) -> None:
    project, base, head = _repo(tmp_path, RULE)
    first = _render(project, tmp_path, base, head)
    _record_prior(project, base)
    repeat = _render(project, tmp_path, base, head)
    assert "## Prior review" in repeat
    for brief in (first, repeat):
        assert "## Repository rules\n\n- `keep records` — Keep saved records." in brief


@pytest.mark.parametrize(
    ("table", "message"),
    [
        (None, "cannot load"),
        ("", "non-empty"),
        (RULE * 2, "duplicate"),
        ('[[rule]]\nname = "incomplete"\n', "description"),
    ],
)
def test_invalid_catalog_stops_review(tmp_path: Path, table: str | None, message: str) -> None:
    project, base, head = _repo(tmp_path, table)
    with pytest.raises(ProjectConfigError, match=message) as exc:
        _render(project, tmp_path, base, head)
    assert str(tmp_path / "rules.toml") in str(exc.value)
    with pytest.raises(ProjectConfigError, match=message) as exc:
        judge_review(project, tmp_path, "p1", head, FINDING)
    assert str(tmp_path / "rules.toml") in str(exc.value)


@pytest.mark.parametrize("repeat", [False, True])
def test_review_judges_rule_names_before_follow_up_routing(tmp_path: Path, repeat: bool) -> None:
    project, base, head = _repo(tmp_path, RULE)
    if repeat:
        _record_prior(project, base)
    accepted, _ = judge_review(project, tmp_path, "p1", head, FINDING)
    assert validate_reviewer_output(accepted)["verdict"] == "NEEDS_WORK"
    unknown = FINDING.replace("requirement: keep records", "requirement: invented rule")
    judged, follow_ups = judge_review(project, tmp_path, "p1", head, unknown)
    result = validate_reviewer_output(judged)
    assert result["verdict"] == "PASS"
    assert result["demoted"] == ["phase:repo-rule"]
    assert parse_recorded_review(judged) == result
    assert follow_ups == {}


def test_repository_catalog_ships_three_trusted_rules() -> None:
    root = Path(__file__).resolve().parents[2]
    config = load_project_config(root)
    rules_path = "docs/review-rules.toml"
    assert config.review.rules == rules_path
    assert rules_path in config.verification.trust_surface.paths
    assert set(load_review_rules(root, rules_path)) == {
        "no silent fallback",
        "no swallowed failure",
        "no repo-specific name in shipped code",
    }

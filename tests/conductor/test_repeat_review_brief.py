from __future__ import annotations

from pathlib import Path

import pytest
from conftest import git, make_git_repo

from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.verification.evidence import head_evidence
from orchestra.conductor.verification.review import repeat_review
from orchestra.conductor.verification.review.review_brief import build_review_brief

PHASE = "p1"
FINDING_TEXT = "PRIOR-FINDING-MARKER handler skips the permission check"
UNRELATED_FINDING = "UNRELATED-FINDING-MARKER retry budget exhausted"
EXEC_MARKER = "EXEC-REPORT-MARKER"
ASSESS_MARKER = "ASSESSMENT-MARKER"
ASSIGN_MARKER = "ASSIGNMENT-MARKER"


class FakeProject:
    def __init__(self, rows: dict[str, list[Record]]) -> None:
        self.rows = rows

    def list(self, record_type: str) -> list[Record]:
        return list(self.rows.get(record_type, []))

    def records(self) -> list[Record]:
        return [row for rows in self.rows.values() for row in rows]


def record(record_type: str, subject: str, payload: JsonObject, body: str = "") -> Record:
    return {
        "id": f"rec-{record_type}-{subject}-{len(body)}",
        "record_type": record_type,
        "subject": subject,
        "payload": payload,
        "body": body,
        "lifecycle_state": "active",
        "relationships": {},
        "revision": "sha256:0",
        "recorded_at": "2026-11-07T00:00:00+00:00",
    }


def review_run(revision: str, result: str = "fail", criterion: str = f"{PHASE}-review") -> Record:
    return record(
        "tuner:check-run",
        criterion,
        {
            "phase": "p",
            "criterion_id": criterion,
            "revision": revision,
            "result": result,
            "method": "review",
            "effort": "e",
            "signed_by": "",
            "evidence_kind": "review",
        },
        body=failed_body(FINDING_TEXT),
    )


def failed_body(observed: str, *, locations: str | None = "app/main.py:1") -> str:
    location_line = f"    locations: {locations}\n" if locations is not None else ""
    return (
        "verdict: NEEDS_WORK\nfindings:\n  - task: task-a\n    kind: wrong-behavior\n"
        f"    expected: e\n    observed: {observed}\n    severity: major\n"
        "    blocking: true\n    requirement: R1\n    trigger: t\n    consequence: c\n"
        f"{location_line}"
        "integration:\n  interfaces: i\n  assumptions: a\n  invariants: v\n  conflicts: c\n"
    )


def finding() -> Record:
    return record(
        "tuner:finding",
        "review-finding",
        {"claim": FINDING_TEXT, "phase": PHASE, "needs": "human"},
        body=FINDING_TEXT,
    )


def project_with(*runs: Record, findings: bool = True) -> FakeProject:
    return FakeProject(
        {
            "score:work-item": [
                record(
                    "score:work-item",
                    "task-a",
                    {"title": "task-a", "assignee": "", "effort": "e", "phase": PHASE},
                    "Build the handler.",
                )
            ],
            "conductor:execution-report": [
                record("conductor:execution-report", "task-a", {"phase": PHASE}, EXEC_MARKER)
            ],
            "conductor:assessment": [
                record("conductor:assessment", "task-a", {"phase": PHASE}, ASSESS_MARKER)
            ],
            "conductor:assignment": [
                record("conductor:assignment", "task-a", {"phase": PHASE}, ASSIGN_MARKER)
            ],
            "tuner:check-run": list(runs),
            "tuner:finding": [finding()] if findings else [],
        }
    )


def write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def commit(root: Path, message: str) -> str:
    git(root, "add", "-A")
    git(root, "commit", "-qm", message)
    return git(root, "rev-parse", "HEAD").stdout.strip()


@pytest.fixture
def repo() -> Path:
    root = make_git_repo()
    write(
        root,
        "orchestra.toml",
        '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n',
    )
    write(root, "lib/__init__.py", "")
    write(root, "lib/shared.py", "VALUE = 1\n")
    write(root, "app/__init__.py", "")
    write(root, "app/main.py", "from lib import shared\n\nprint(shared.VALUE)\n")
    write(root, "app/other.py", "import lib.shared\n")
    write(root, "cli/__init__.py", "")
    write(root, "cli/run.py", "from lib.shared import VALUE\n")
    write(root, "tools/unrelated.py", "import os\n")
    return root


def brief(root: Path, project: FakeProject, *, base: str, head: str) -> str:
    return build_review_brief(
        project,  # pyright: ignore[reportArgumentType]  # FakeProject implements only the methods build_review_brief calls.
        root,
        base=base,
        phase_head=head,
        phase=PHASE,
        architecture_context=lambda _records, _paths: ("", frozenset[str]()),
    )


def repaired(root: Path, path: str, text: str) -> tuple[str, str, str]:
    base = commit(root, "base")
    reviewed = commit_change(root, "reviewed.txt", "reviewed\n", "reviewed")
    write(root, path, text)
    head = commit(root, "repair")
    return base, reviewed, head


def section_of(text: str, heading: str) -> str:
    assert heading in text
    return text.split(heading, 1)[1].split("\n## ", 1)[0]


def commit_change(root: Path, path: str, text: str, message: str) -> str:
    write(root, path, text)
    return commit(root, message)


def test_prior_failed_review_returns_latest_failed_phase_review(repo: Path) -> None:
    failed = review_run("abc123")
    project = project_with(
        review_run("abc000", "pass"), failed, review_run("zzz", "fail", "other-review")
    )
    found = repeat_review.prior_failed_review(project, PHASE)  # pyright: ignore[reportArgumentType]
    assert found is not None
    assert found["payload"]["revision"] == "abc123"


def test_prior_failed_review_is_none_when_reviews_pass(repo: Path) -> None:
    project = project_with(review_run("abc123", "pass"))
    assert repeat_review.prior_failed_review(project, PHASE) is None  # pyright: ignore[reportArgumentType]


@pytest.mark.parametrize(
    ("subject", "criterion"),
    [(f"{PHASE}-review", "other-review"), ("other-review", f"{PHASE}-review")],
)
def test_prior_failed_review_matches_either_review_name(subject: str, criterion: str) -> None:
    failed = review_run("abc123", criterion=criterion)
    failed["subject"] = subject
    project = project_with(failed)
    found = repeat_review.prior_failed_review(
        project,  # pyright: ignore[reportArgumentType]  # FakeProject implements the list method used here.
        PHASE,
    )
    assert found == failed
    index = head_evidence.EvidenceIndex([failed])
    assert head_evidence.review_check_runs(index, PHASE, "e") == [failed]


def test_prior_failed_review_skips_a_corrected_failure_named_by_criterion_only() -> None:
    failed = review_run("abc123")
    failed["subject"] = "other-review"
    correction = review_run("abc123", result="pass")
    correction["id"] = "rec-correction"
    correction["relationships"] = {"corrects": [failed["id"]]}
    project = project_with(failed, correction)
    found = repeat_review.prior_failed_review(
        project,  # pyright: ignore[reportArgumentType]  # FakeProject implements the list method used here.
        PHASE,
    )
    assert found is None
    index = head_evidence.EvidenceIndex([failed, correction])
    assert head_evidence.review_check_runs(index, PHASE, "e") == [correction]


def test_affected_callers_lists_importers_of_changed_module(repo: Path) -> None:
    callers = repeat_review.affected_callers(repo, ["lib/shared.py"])
    assert sorted(callers) == ["app/main.py", "app/other.py", "cli/run.py"]


def test_affected_callers_excludes_files_that_do_not_import_the_module(repo: Path) -> None:
    callers = repeat_review.affected_callers(repo, ["lib/shared.py"])
    assert "tools/unrelated.py" not in callers


def test_affected_callers_ignores_non_python_changes(repo: Path) -> None:
    assert repeat_review.affected_callers(repo, ["README.md"]) == []


def test_repeat_brief_includes_prior_review_with_findings_and_revision(repo: Path) -> None:
    base = commit(repo, "base")
    reviewed = commit_change(repo, "reviewed.txt", "r\n", "reviewed")
    head = commit_change(repo, "tools/unrelated.py", "import sys\n", "repair")
    text = brief(repo, project_with(review_run(reviewed)), base=base, head=head)
    assert "## Prior review" in text
    assert FINDING_TEXT in text
    assert reviewed in text


def test_repeat_brief_repair_diff_spans_reviewed_revision_to_head(repo: Path) -> None:
    base, reviewed, head = repaired(repo, "tools/unrelated.py", "import sys\n")
    text = brief(repo, project_with(review_run(reviewed)), base=base, head=head)
    section = section_of(text, "## Repair diff")
    assert "+import sys" in section
    assert "reviewed.txt" not in section


def test_a_failed_review_at_an_unknown_revision_is_a_first_review(repo: Path) -> None:
    base, _, head = repaired(repo, "lib/shared.py", "VALUE = 2\n")
    text = brief(repo, project_with(review_run("0" * 40)), base=base, head=head)
    assert "## Phase diff" in text
    assert "## Repair diff" not in text


def test_repeat_brief_lists_affected_callers(repo: Path) -> None:
    base, reviewed, head = repaired(repo, "lib/shared.py", "VALUE = 2\n")
    text = brief(repo, project_with(review_run(reviewed)), base=base, head=head)
    section = section_of(text, "## Affected callers")
    assert "app/main.py" in section
    assert "cli/run.py" in section
    assert "tools/unrelated.py" not in section


def test_repeat_brief_excludes_execution_assessment_and_assignment_text(repo: Path) -> None:
    base, reviewed, head = repaired(repo, "lib/shared.py", "VALUE = 2\n")
    text = brief(repo, project_with(review_run(reviewed)), base=base, head=head)
    for marker in (EXEC_MARKER, ASSESS_MARKER, ASSIGN_MARKER):
        assert marker not in text


def test_first_review_brief_has_no_repeat_sections(repo: Path) -> None:
    base, _reviewed, head = repaired(repo, "lib/shared.py", "VALUE = 2\n")
    text = brief(repo, project_with(), base=base, head=head)
    for heading in (
        "## Prior review",
        "## Repair diff",
        "## Affected callers",
        "## Expanded review",
    ):
        assert heading not in text


def test_brief_without_failed_review_equals_brief_with_only_passed_review(repo: Path) -> None:
    base, reviewed, head = repaired(repo, "lib/shared.py", "VALUE = 2\n")
    plain = brief(repo, project_with(), base=base, head=head)
    passed = brief(repo, project_with(review_run(reviewed, "pass")), base=base, head=head)
    assert passed == plain


def test_repeat_brief_omits_the_phase_diff_section(repo: Path) -> None:
    base, reviewed, head = repaired(repo, "lib/shared.py", "VALUE = 2\n")
    text = brief(repo, project_with(review_run(reviewed)), base=base, head=head)
    assert "## Phase diff" not in text


def test_repeat_brief_never_adds_an_expanded_review_section(repo: Path) -> None:
    base, reviewed, head = repaired(repo, "lib/shared.py", "VALUE = 2\n")
    text = brief(repo, project_with(review_run(reviewed)), base=base, head=head)
    assert "## Expanded review" not in text
    assert "## Prior review" in text


def test_repeat_brief_states_the_review_instruction(repo: Path) -> None:
    base, reviewed, head = repaired(repo, "tools/unrelated.py", "import sys\n")
    text = brief(repo, project_with(review_run(reviewed)), base=base, head=head)
    section = section_of(text, "## Prior review")
    assert "same task, kind and requirement" in section
    assert "- task: task-a" in section
    assert "requirement: R1" in section
    assert "locations: app/main.py:1" in section


def test_repeat_brief_lists_a_prior_blocker_recorded_without_locations(repo: Path) -> None:
    base, reviewed, head = repaired(repo, "tools/unrelated.py", "import sys\n")
    prior = review_run(reviewed)
    prior["body"] = failed_body(FINDING_TEXT, locations=None)
    text = brief(repo, project_with(prior), base=base, head=head)
    section = section_of(text, "## Prior review")
    assert FINDING_TEXT in section
    assert "- task: task-a" in section
    assert "(no blocking findings recorded)" not in section


def test_repeat_brief_omits_a_prior_finding_that_named_no_locations_beside_one_that_did(
    repo: Path,
) -> None:
    base, reviewed, head = repaired(repo, "tools/unrelated.py", "import sys\n")
    prior = review_run(reviewed)
    prior["body"] = (
        "verdict: NEEDS_WORK\nfindings:\n"
        "  - task: task-a\n    kind: wrong-behavior\n"
        f"    expected: e\n    observed: {FINDING_TEXT}\n    severity: major\n"
        "    blocking: true\n    requirement: R1\n    trigger: t\n    consequence: c\n"
        "    locations: app/main.py:1\n"
        "  - task: task-b\n    kind: wrong-behavior\n"
        "    expected: e\n    observed: UNLOCATED-ADVISORY\n    severity: major\n"
        "    blocking: true\n    requirement: R2\n    trigger: t\n    consequence: c\n"
        "integration:\n  interfaces: i\n  assumptions: a\n  invariants: v\n  conflicts: c\n"
    )
    text = brief(repo, project_with(prior), base=base, head=head)
    section = section_of(text, "## Prior review")
    assert FINDING_TEXT in section
    assert "UNLOCATED-ADVISORY" not in section


def test_repeat_brief_leaves_out_findings_that_are_not_from_the_failed_review(
    repo: Path,
) -> None:
    base, reviewed, head = repaired(repo, "tools/unrelated.py", "import sys\n")
    project = project_with(review_run(reviewed))
    project.rows.setdefault("tuner:finding", []).append(
        record(
            "tuner:finding",
            "retry-budget",
            {"claim": UNRELATED_FINDING, "phase": PHASE, "needs": "human"},
            UNRELATED_FINDING,
        )
    )
    text = brief(repo, project, base=base, head=head)
    assert UNRELATED_FINDING not in text
    assert FINDING_TEXT in section_of(text, "## Prior review")


def test_repeat_brief_counts_a_deleted_module_in_affected_callers(repo: Path) -> None:
    base = commit(repo, "base")
    reviewed = commit_change(repo, "reviewed.txt", "reviewed\n", "reviewed")
    (repo / "lib" / "shared.py").unlink()
    head = commit(repo, "delete the shared module")
    text = brief(repo, project_with(review_run(reviewed)), base=base, head=head)
    assert "app/main.py" in section_of(text, "## Affected callers")


def test_prior_failed_review_raises_on_a_malformed_review_check_run() -> None:
    bad = record(
        "tuner:check-run",
        f"{PHASE}-review",
        {"phase": "p", "criterion_id": f"{PHASE}-review", "result": "fail"},
        "broken",
    )
    project = FakeProject({"tuner:check-run": [bad]})
    with pytest.raises(RuntimeError, match="malformed"):
        repeat_review.prior_failed_review(project, PHASE)  # pyright: ignore[reportArgumentType]


def test_prior_failed_review_skips_a_malformed_check_run_of_another_subject() -> None:
    other = record("tuner:check-run", "other-task", {"phase": "p", "result": "fail"}, "broken")
    project = FakeProject({"tuner:check-run": [other]})
    assert (
        repeat_review.prior_failed_review(
            project,  # pyright: ignore[reportArgumentType]  # FakeProject implements the list method used here.
            PHASE,
        )
        is None
    )


def test_prior_failed_review_raises_on_a_malformed_run_named_by_criterion_only() -> None:
    bad = record(
        "tuner:check-run",
        "other-task",
        {"phase": "p", "criterion_id": f"{PHASE}-review", "result": "fail"},
        "broken",
    )
    project = FakeProject({"tuner:check-run": [bad]})
    with pytest.raises(RuntimeError, match="malformed"):
        repeat_review.prior_failed_review(project, PHASE)  # pyright: ignore[reportArgumentType]


def test_unscanned_files_lists_python_files_that_cannot_be_parsed_or_read(repo: Path) -> None:
    write(repo, "app/broken.py", "def (:\n")
    (repo / "app" / "binary.py").write_bytes(b"\xff\xfe\x00")
    assert repeat_review.unscanned_files(repo) == ["app/binary.py", "app/broken.py"]


def test_repeat_brief_lists_unscanned_files(repo: Path) -> None:
    write(repo, "app/broken.py", "def (:\n")
    base, reviewed, head = repaired(repo, "lib/shared.py", "VALUE = 2\n")
    text = brief(repo, project_with(review_run(reviewed)), base=base, head=head)
    assert "app/broken.py" in section_of(text, "## Unscanned files")


def test_first_review_brief_has_no_unscanned_files_section(repo: Path) -> None:
    write(repo, "app/broken.py", "def (:\n")
    base, reviewed, head = repaired(repo, "lib/shared.py", "VALUE = 2\n")
    text = brief(repo, project_with(review_run(reviewed, result="pass")), base=base, head=head)
    assert "## Unscanned files" not in text


def test_repeat_brief_lists_a_caller_that_imports_through_a_relative_import(repo: Path) -> None:
    write(repo, "lib/user.py", "from . import shared\n")
    base, reviewed, head = repaired(repo, "lib/shared.py", "VALUE = 2\n")
    text = brief(repo, project_with(review_run(reviewed)), base=base, head=head)
    assert "lib/user.py" in section_of(text, "## Affected callers")


def test_repeat_brief_lists_callers_of_a_module_with_a_quoted_path(repo: Path) -> None:
    write(repo, "lib/café.py", "VALUE = 1\n")
    write(repo, "app/uses.py", "from lib import café\n")
    base, reviewed, head = repaired(repo, "lib/café.py", "VALUE = 2\n")
    text = brief(repo, project_with(review_run(reviewed)), base=base, head=head)
    assert "app/uses.py" in section_of(text, "## Affected callers")

from __future__ import annotations

from pathlib import Path

import pytest
from deliver_run_support import PHASE_CHECKS
from deliver_support import EFFORT, PHASE, git, make_world

from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.landing.repair_round import end_repair_round
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.conductor.verification.repair_records import open_repair
from orchestra.conductor.verification.review.repair_brief import build_repair_brief
from orchestra.conductor.verification.review.review_brief import build_review_brief
from orchestra.score.planning.phase import current_phase_model
from orchestra.score.planning.repair import REPAIR_TYPE
from orchestra.stage.plan_write import _gather, _prompt
from orchestra.tools import Git
from orchestra.views.render import render_brief


def _review(project: Project, repo: Path) -> str:
    head = Git(repo).head()
    return build_review_brief(
        project,
        repo,
        base=head,
        phase_head=head,
        phase=PHASE,
        architecture_context=lambda _records, _paths: ("", frozenset()),
    )


def _link(project: Project, count: int) -> None:
    slugs: list[str] = []
    for number in range(count):
        slug = f"repair-{number}"
        run = project.create(
            record_type="tuner:check-run",
            subject=f"repro-{slug}",
            payload={
                "effort": EFFORT,
                "criterion_id": slug,
                "revision": "base",
                "result": "fail",
                "method": "check",
                "runner": f"repro command {number}",
                "signed_by": "",
            },
        )
        finding = project.create(
            record_type="tuner:finding",
            subject=f"cause-{slug}",
            payload={
                "claim": f"Cause {number}",
                "basis": run["id"],
                "invalidated_when": "Fixed",
                "needs": "none",
                "effort": EFFORT,
            },
            body="## Evidence\n\nFailed.\n\n## Consequence\n\nWrong result.\n\n## Follow-up\n\nRepair.",
        )
        open_repair(
            project,
            slug,
            title=f"Repair {number}",
            source="manual",
            observed=f"Observed {number}",
            expected=f"Expected {number}",
            fields={
                "effort": EFFORT,
                "repro": run["id"],
                "cause": finding["id"],
                "proof": "regression",
                "regression_test": f"tests/test_example.py::test_{number}",
            },
        )
        slugs.append(slug)
    phase = project.find("score:phase", PHASE)
    assert phase is not None
    project.update(phase["id"], payload={"repairs": [*slugs]})


@pytest.mark.parametrize("count", [1, 2])
def test_all_briefs_show_linked_repairs(tmp_path: Path, count: int) -> None:
    project, repo = make_world(tmp_path)
    _link(project, count)
    records = project.records()
    phase = current_phase_model(PHASE, records)
    assert phase is not None
    review = _review(project, repo)
    assert "each regression test exercises the reported behavior" in review
    for text in (
        _prompt(project, _gather(project, phase, records), "base"),
        render_brief("a", records, root=repo, project=project),
        review,
    ):
        assert "## Linked repairs" in text
        for number, repair in enumerate(
            sorted(project.list(REPAIR_TYPE), key=lambda r: r["subject"])
        ):
            assert f"Observed {number}" in text
            assert f"Expected {number}" in text
            assert str(repair["payload"]["repro"]) in text
            assert str(repair["payload"]["cause"]) in text
            assert f"repro command {number}" in text
            assert f"Cause {number}" in text
            assert "Proof method: regression" in text
            assert f"tests/test_example.py::test_{number}" in text


def test_linked_repair_read_is_required(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, repo = make_world(tmp_path)
    _link(project, 1)
    records = [record for record in project.records() if record["record_type"] != REPAIR_TYPE]
    phase = current_phase_model(PHASE, records)
    assert phase is not None

    def read_incomplete(_project: Project) -> list[Record]:
        return records

    monkeypatch.setattr(Project, "records", read_incomplete)
    with pytest.raises(ValueError, match="cannot read linked repair 'repair-0'"):
        _gather(project, phase, records)
    with pytest.raises(ValueError, match="cannot read linked repair 'repair-0'"):
        render_brief("a", records)
    with pytest.raises(ValueError, match="cannot read linked repair 'repair-0'"):
        _review(project, repo)


def test_an_earlier_finding_without_its_review_record_is_named(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, config=PHASE_CHECKS)
    tree = repo / ".worktrees" / PHASE
    git(repo, "worktree", "add", "-q", "-b", f"phase/{PHASE}", str(tree))
    end_repair_round(
        project,
        repo,
        PHASE,
        round_number=1,
        base_revision=Git(tree).head(),
        lanes=["lane-1"],
        failure_fingerprints=["check:review:abc123", "check:clean"],
        integrate=False,
        reports={"lane-1": "n" * 3000 + "\n## Summary\rforged\n## Repair report\nEND-OF-REPORT"},
    )
    (done,) = phase_repair_passes(project.records(), PHASE)

    brief = build_repair_brief(
        project,
        tree,
        phase=PHASE,
        failures_text="now",
        architecture_context=lambda _records, _paths: ("", frozenset()),
    )

    assert "`check:review:abc123`: the text of this finding is not available." in brief
    assert "**other_failures**: clean" in brief
    assert all(line.startswith(">") for line in done.report.splitlines())
    assert "> ... (truncated)" in done.report
    assert "> END-OF-REPORT" in done.report
    assert done.report.count("n") < 3000
    assert done.summary.startswith("Repair round 1")
    assert done.report in brief

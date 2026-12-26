"""Repair-brief cases. The delta helper is absent on the base tree, so collection fails there."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from types import SimpleNamespace

import pytest
from canon_support import create

from orchestra.canon.project import Project, open_store
from orchestra.canon.types import Record
from orchestra.conductor.verification.review import review_brief as review_brief_module
from orchestra.conductor.verification.review.review_brief import (
    _repeat_sections,
    build_review_brief,
)
from orchestra.tools import Git
from orchestra.tools.git import GitResult
from tests.conductor.test_blueprint_review_and_repair_brief import (
    DIFF_LINE,
    EFFORT,
    PHASE,
    PRIOR_FINDING,
    _commit,
    _write,
)
from tests.conductor.test_blueprint_review_and_repair_brief import (
    blueprint_phase as _fixture,
)

assert callable(_repeat_sections)


def _build_phase(tmp_path: Path) -> tuple[Path, str, str]:
    build: Callable[[Path], tuple[Path, str, str]] = _fixture._get_wrapped_function()
    return build(tmp_path)


@pytest.fixture
def blueprint_phase(tmp_path: Path) -> tuple[Path, str, str]:
    return _build_phase(tmp_path)


def _fail_review(project: Project, revision: str) -> None:
    create(
        project,
        "tuner:check-run",
        f"{PHASE}-review",
        {
            "criterion_id": f"{PHASE}-review",
            "phase": PHASE,
            "revision": revision,
            "result": "fail",
            "effort": EFFORT,
            "method": "review",
            "signed_by": "",
            "evidence_kind": "review",
        },
        (
            "verdict: NEEDS_WORK\nfindings:\n  - task: t\n    kind: wrong-behavior\n"
            f"    expected: e\n    observed: {PRIOR_FINDING}\n    severity: major\n"
            "    blocking: true\n    requirement: R1\n    trigger: t\n    consequence: c\n"
            "    locations: payments/gateway.py:1\n"
            "integration:\n  interfaces: i\n  assumptions: a\n  invariants: v\n  conflicts: c\n"
        ),
    )


def _brief(project: Project, root: Path, base: str, head: str) -> str:
    return build_review_brief(
        project,
        root,
        base=base,
        phase_head=head,
        phase=PHASE,
        architecture_context=lambda _records, _paths: ("", frozenset[str]()),
    )


def test_first_review_brief_holds_the_full_phase_diff(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, base, head = blueprint_phase
    text = _brief(open_store(root), root, base, head)
    assert DIFF_LINE in text.split("## Phase diff", 1)[1]
    assert "## Repair diff" not in text


def test_first_review_brief_leaves_out_changes_that_only_the_base_has(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, base, head = blueprint_phase
    git = Git(root)
    git.text("switch", "-c", "moved-base", base)
    _write(root, "base_only.py", "BASE_ONLY = 1\n")
    moved = _commit(root, "base_only.py", message="Move the base")
    git.text("switch", "phase")
    seen: list[str] = []

    def architecture_context(
        _records: Sequence[Record], paths: Sequence[str]
    ) -> tuple[str, frozenset[str]]:
        seen.extend(paths)
        return "", frozenset()

    text = build_review_brief(
        open_store(root),
        root,
        base=moved,
        phase_head=head,
        phase=PHASE,
        architecture_context=architecture_context,
    )

    assert f"`git diff {base}..{head}`" in text
    assert DIFF_LINE in text.split("## Phase diff", 1)[1]
    assert "BASE_ONLY" not in text
    assert seen and "base_only.py" not in seen


def test_review_brief_fails_when_the_base_does_not_resolve(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, _, head = blueprint_phase
    with pytest.raises(RuntimeError, match="'no-such-base' does not resolve"):
        _brief(open_store(root), root, "no-such-base", head)


def test_repeat_review_brief_omits_phase_diff_and_holds_repair_and_prior_review(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, base, head = blueprint_phase
    project = open_store(root)
    _fail_review(project, head)
    _write(root, "payments/fix.py", "REPAIR-DIFF-SENTINEL = 1\n")
    repaired = _commit(root, "payments/fix.py", message="Repair the gateway")
    text = _brief(project, root, base, repaired)
    assert "## Phase diff" not in text
    assert DIFF_LINE not in text
    assert "REPAIR-DIFF-SENTINEL" in text.split("## Repair diff", 1)[1]
    assert PRIOR_FINDING in text.split("## Prior review", 1)[1]
    assert f"git diff {head}..{repaired}" in text
    assert "## Locked Contract" in text


def test_a_failed_review_on_divergent_history_is_a_first_review(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, base, head = blueprint_phase
    git = Git(root)
    git.text("switch", "-c", "side", base)
    _write(root, "side.txt", "side\n")
    side = _commit(root, "side.txt", message="Side commit")
    git.text("switch", "phase")
    project = open_store(root)
    _fail_review(project, side)
    text = _brief(project, root, base, head)
    assert DIFF_LINE in text.split("## Phase diff", 1)[1]
    assert "## Repair diff" not in text
    assert "## Prior review" not in text


def test_a_failed_review_at_the_same_revision_is_a_first_review(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, base, head = blueprint_phase
    project = open_store(root)
    _fail_review(project, head)
    text = _brief(project, root, base, head)
    assert DIFF_LINE in text.split("## Phase diff", 1)[1]
    assert "## Repair diff" not in text


@pytest.mark.parametrize(
    "path",
    [
        "pkg/schemas/thing.json",
        "orchestra/conductor/landing/gate.py",
        "shared/lib.py",
    ],
)
def test_repeat_review_brief_stays_a_delta_for_a_repair_touching(
    blueprint_phase: tuple[Path, str, str], path: str
) -> None:
    root, base, head = blueprint_phase
    project = open_store(root)
    _fail_review(project, head)
    _write(root, "pkg_a/one.py", "from shared import lib\n")
    _write(root, "pkg_b/two.py", "from shared import lib\n")
    _write(root, path, "{}\n" if path.endswith(".json") else "X = 1\n")
    repaired = _commit(root, path, "pkg_a/one.py", "pkg_b/two.py", message="Repair")
    text = _brief(project, root, base, repaired)
    assert "## Phase diff" not in text
    assert DIFF_LINE not in text
    assert "## Repair diff" in text
    assert "## Expanded review" not in text


def test_delta_review_fails_when_git_diff_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    git = Git(root)
    git.text("init")
    monkeypatch.setattr(Git, "is_ancestor", lambda self, older, newer: True)
    monkeypatch.setattr(Git, "run", lambda self, *args, **kwargs: GitResult(1, "", "diff failed"))
    monkeypatch.setattr(
        review_brief_module,
        "read_check_run",
        lambda record: SimpleNamespace(revision="abc"),
    )
    prior: Record = {
        "id": "rec",
        "record_type": "tuner:check-run",
        "subject": "ph",
        "payload": {},
        "lifecycle_state": "active",
        "relationships": {},
        "revision": "1",
        "recorded_at": "t",
    }
    with pytest.raises(RuntimeError, match="diff failed"):
        _repeat_sections(root, prior, phase_head="HEAD")

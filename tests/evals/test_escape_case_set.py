from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from evals.seeded_defects.cases import Case, CaseSetError, load_case_set
from orchestra.tools.git import Git

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "evals" / "seeded_defects" / "cases"

ESCAPES = {
    "escape-outcome-rewrite": ("1cdd49701", "orchestra/stage/deliver/finish.py"),
    "escape-sibling-write-root": ("78f9e0c06", "orchestra/stage/deliver/context.py"),
    "escape-plugin-repo-names": ("6fa3ad8bb", "orchestra/tuner/selection/impacted.py"),
    "escape-milestone-goal": ("861b212b7", "orchestra/score/planning/milestone.py"),
    "escape-interrupted-ledger": ("93a98c9bc", "orchestra/stage/deliver/routing.py"),
    "escape-replay-no-reason": (
        "c4e6e186f",
        "orchestra/conductor/verification/levels/base_run.py",
    ),
    "escape-remote-sync-failure": ("1e1c301f6", "dashboard/backend/server/service.py"),
    "escape-forced-fetch-branches": ("1e1c301f6", "dashboard/deployment/__main__.py"),
}


def _copy_case(tmp_path: Path, name: str) -> Path:
    directory = tmp_path / "cases"
    directory.mkdir()
    shutil.copytree(CASES / name, directory / name)
    return directory


@pytest.fixture(scope="module")
def loaded() -> dict[str, Case]:
    return {case.id: case for case in load_case_set(CASES, ROOT) if case.kind == "real-escape"}


def test_each_root_cause_has_one_real_escape_case(loaded: dict[str, Case]) -> None:
    assert set(loaded) == set(ESCAPES)
    assert {case.kind for case in loaded.values()} == {"real-escape"}
    on_disk = {
        path.parent.name
        for path in CASES.glob("*/case.json")
        if json.loads(path.read_text())["kind"] == "real-escape"
    }
    assert on_disk == set(ESCAPES)


@pytest.mark.parametrize("name", sorted(ESCAPES))
def test_the_landing_commit_is_in_the_history_of_the_checkout(
    name: str, loaded: dict[str, Case]
) -> None:
    commit, _ = ESCAPES[name]
    git = Git(ROOT)
    full = git.text("rev-parse", f"{commit}^{{commit}}")

    assert loaded[name].revision == full, name
    assert git.is_ancestor(full, "HEAD"), name


@pytest.mark.parametrize("name", sorted(ESCAPES))
def test_the_patch_applies_and_changes_the_expected_file(
    name: str, loaded: dict[str, Case]
) -> None:
    _, expected = ESCAPES[name]
    case = loaded[name]

    assert case.patch is not None, name
    assert case.expected_files == {expected}, name
    touched = re.findall(r"^diff --git a/(\S+) b/", case.patch.read_text(), re.MULTILINE)
    assert expected in touched, name
    assert any(path.startswith("tests/") for path in touched)


@pytest.mark.parametrize("name", sorted(ESCAPES))
def test_the_case_holds_one_specification_and_an_empty_baseline(name: str) -> None:
    folder = CASES / name
    records = json.loads((folder / "records.json").read_text())
    meta = json.loads((folder / "case.json").read_text())

    assert [record["record_type"] for record in records] == ["specification"]
    assert records[0]["subject"] == meta["phase"]
    assert records[0]["body"].startswith("## Requirements")
    assert json.loads((folder / "baseline.json").read_text()) == {}


def test_a_case_with_no_patch_is_named(tmp_path: Path) -> None:
    directory = _copy_case(tmp_path, "escape-milestone-goal")
    (directory / "escape-milestone-goal" / "defect.patch").unlink()

    with pytest.raises(CaseSetError, match=r"escape-milestone-goal: defect case has no patch"):
        load_case_set(directory, ROOT)


def test_a_case_with_no_expected_file_is_named(tmp_path: Path) -> None:
    directory = _copy_case(tmp_path, "escape-milestone-goal")
    meta_path = directory / "escape-milestone-goal" / "case.json"
    meta = json.loads(meta_path.read_text())
    meta["expected_files"] = []
    meta_path.write_text(json.dumps(meta))

    with pytest.raises(CaseSetError, match=r"escape-milestone-goal: defect case has no expected"):
        load_case_set(directory, ROOT)


def test_a_patch_that_does_not_apply_is_named(tmp_path: Path) -> None:
    directory = _copy_case(tmp_path, "escape-milestone-goal")
    patch = directory / "escape-milestone-goal" / "defect.patch"
    patch.write_text(
        patch.read_text().replace("-    goal = body_section", "-    nothing = body_section")
    )

    with pytest.raises(CaseSetError, match=r"escape-milestone-goal: patch does not apply"):
        load_case_set(directory, ROOT)

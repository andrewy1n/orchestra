import json
from pathlib import Path

import pytest

from evals.planner.cases import Case, load_case_set
from evals.planner.fixture import call_fixture

REPO = Path(__file__).resolve().parents[2]
CASES = load_case_set(REPO / "evals" / "planner" / "cases")


def test_load_committed_planner_case_set() -> None:
    assert {case.id for case in CASES} == {
        "deliver-run-driver",
        "obligation-plan-resolver",
        "meta-verifiers",
        "dashboard-blueprint-views",
        "phase-gate-and-proof-packet",
    }
    for case in CASES:
        assert case.phase == case.id
        assert sorted(case.calibration) == sorted(deviation.id for deviation in case.deviations)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.id)
def test_committed_case_seeds_a_store_under_the_current_schemas(case: Case) -> None:
    records = json.loads(case.records.read_text(encoding="utf-8"))
    with call_fixture(REPO, case.base_revision, records, plan_time=case.plan_time) as (tree, env):
        assert tree.is_dir()
        assert Path(env["CANON_STORE"]).exists()

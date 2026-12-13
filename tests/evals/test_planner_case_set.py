from pathlib import Path

from evals.planner.cases import load_case_set


def test_load_committed_planner_case_set() -> None:
    directory = Path(__file__).resolve().parents[2] / "evals" / "planner" / "cases"
    cases = load_case_set(directory)

    assert {case.id for case in cases} == {
        "deliver-run-driver",
        "obligation-plan-resolver",
        "meta-verifiers",
        "dashboard-blueprint-views",
        "phase-gate-and-proof-packet",
    }
    for case in cases:
        assert case.phase == case.id
        assert sorted(case.calibration) == sorted(deviation.id for deviation in case.deviations)

from pathlib import Path

from orchestra.canon.project_config import load_project_config
from orchestra.conductor.landing import ci_parity

ROOT = Path(__file__).resolve().parents[2]


def test_repo_has_no_separate_check_list_file() -> None:
    assert not list(ROOT.glob("ci-*.toml"))


def test_task_level_runs_lint_format_and_types_at_task_close() -> None:
    config = load_project_config(ROOT)
    level = config.levels["task"]
    assert level.trigger == "task-close"
    assert set(level.checks) == {
        "ruff-check",
        "ruff-format",
        "types",
        "test-impacted",
        "meta-trust-surface",
        "meta-test-churn",
        "meta-diff-coverage",
    }
    suites = {"test-canon", "test-tuner", "test-orchestra"}
    assert suites <= set(config.levels["land"].checks)
    assert config.checks["test-canon"].inputs == (
        "orchestra/**",
        "dashboard/backend/**",
        "tests/**",
        "pyproject.toml",
        "uv.lock",
        "orchestra.toml",
    )
    assert config.checks["test-tuner"].inputs == config.checks["test-canon"].inputs
    assert config.checks["test-orchestra"].inputs == (
        "orchestra/**",
        "dashboard/**",
        "tests/**",
        "pyproject.toml",
        "uv.lock",
        "orchestra.toml",
    )


def test_phase_level_runs_unit_suites_and_review_at_phase_verify() -> None:
    config = load_project_config(ROOT)
    level = config.levels["phase"]
    assert level.trigger == "phase-verify"
    assert set(level.checks) == {
        "test-canon",
        "test-tuner",
        "test-orchestra",
        "meta-trust-surface",
        "meta-test-churn",
        "meta-base-replay",
        "meta-diff-coverage",
        "meta-sensitivity",
        "review",
    }
    assert config.checks["review"].plugin == "review"
    assert config.checks["review"].gate == "block"


def test_land_level_carries_every_former_land_check_and_ci_parity() -> None:
    config = load_project_config(ROOT)
    level = config.levels["land"]
    assert level.trigger == "land"
    assert {"ci-parity", "types", "test-orchestra", "wheel-smoke", "semgrep-scan"} <= set(
        level.checks
    )


def test_real_ci_workflow_agrees_with_the_catalog() -> None:
    assert ci_parity.problems(ROOT) == []


def test_scheduled_level_builds_the_coverage_map() -> None:
    config = load_project_config(ROOT)
    assert "coverage-map" in config.levels["scheduled"].checks


def _land_order() -> list[str]:
    return list(load_project_config(ROOT).levels["land"].checks)


def test_frontend_install_precedes_frontend_checks_in_the_land_level() -> None:
    order = _land_order()
    frontend = [i for i, name in enumerate(order) if name.startswith("frontend-")]
    assert order.index("frontend-install") == min(frontend)


def test_test_orchestra_runs_after_frontend_build_in_the_land_level() -> None:
    order = _land_order()
    assert order.index("frontend-build") < order.index("test-orchestra")


def test_python_checks_run_through_uv() -> None:
    config = load_project_config(ROOT)
    bare = [
        check.command
        for check in config.checks.values()
        if check.command is not None and check.command.startswith(("python3 ", "python "))
    ]
    assert not bare

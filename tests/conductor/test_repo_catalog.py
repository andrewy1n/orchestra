from dataclasses import replace
from pathlib import Path

from orchestra.conductor.landing import ci_parity
from orchestra.config.project_config import load_project_config
from orchestra.tuner.catalog.scope import paths_in_scope
from orchestra.tuner.catalog.select import select_checks

ROOT = Path(__file__).resolve().parents[2]
SPLIT_SUITES = {
    "test-guards": ("architecture", "static", ("guards",)),
    "test-conductor": ("regression", "unit", ("conductor",)),
    "test-deliver": ("regression", "unit", ("deliver",)),
    "test-skills": ("regression", "unit", ("skills",)),
    "test-stage-views": ("regression", "unit", ("stage",)),
    "test-score": ("regression", "unit", ("score",)),
    "test-composer": ("regression", "unit", ("composer",)),
    "test-dashboard": ("regression", "unit", ("dashboard",)),
    "test-tools": ("regression", "unit", ("tools",)),
    "test-installer": ("regression", "unit", ("installer",)),
    "test-evals": ("regression", "unit", ("evals",)),
    "test-contracts": (
        "boundary",
        "boundary",
        (
            "interfaces",
            "boundary_failures",
            "record_readers",
        ),
    ),
    "test-integration": ("integration", "system", ("integration",)),
    "test-packaging": ("integration", "installed", ("packaging",)),
}
PYTHON_SUITES = {"test-canon", "test-config", "test-tuner", *SPLIT_SUITES}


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
    }


def test_phase_level_runs_unit_suites_and_review_at_phase_verify() -> None:
    config = load_project_config(ROOT)
    level = config.levels["phase"]
    assert level.trigger == "phase-verify"
    assert set(level.checks) == {
        *PYTHON_SUITES,
        "installer-agents",
        "plugin-names",
        "canon-schema-snapshots",
        "import-boundaries",
        "semgrep-test-blocking",
        "semgrep-test-secrets",
        "semgrep-test-assertions",
        "semgrep-assertion-baseline",
        "semgrep-scan",
        "frontend-install",
        "frontend-lint",
        "frontend-check",
        "frontend-test",
        "frontend-install-chromium",
        "wheel-smoke",
        "frontend-build",
        "frontend-e2e",
        "frontend-capture",
        "python-policy",
        "suppression-reasons",
        "canon-validate",
        "meta-trust-surface",
        "meta-test-churn",
        "review",
    }
    assert config.checks["review"].plugin == "review"
    assert config.checks["review"].gate == "block"


def test_land_level_runs_only_static_checks() -> None:
    config = load_project_config(ROOT)
    level = config.levels["land"]
    assert level.trigger == "land"
    assert {"ci-parity", "types", "ruff-check", "ruff-format"} <= set(level.checks)
    assert {config.checks[name].kind for name in level.checks} == {"static"}


def test_ci_must_run_every_suite_and_browser_check() -> None:
    config = load_project_config(ROOT)
    assert {
        *PYTHON_SUITES,
        "semgrep-scan",
        "semgrep-assertion-baseline",
        "frontend-test",
        "frontend-e2e",
        "wheel-smoke",
    } <= set(config.ci.checks)


def test_ci_or_a_store_check_covers_every_blocking_phase_check() -> None:
    config = load_project_config(ROOT)
    blocking = {
        selected.check.id
        for selected in select_checks(config, "phase-verify")
        if selected.gate == "block" and selected.check.command is not None
    }
    assert blocking - {*config.ci.checks, *config.levels["land"].checks} == {
        "canon-validate",
        "frontend-capture",
    }


def test_real_ci_workflow_agrees_with_the_catalog() -> None:
    assert ci_parity.problems(ROOT) == []


def test_scheduled_levels_run_the_suites_and_the_coverage_map_apart() -> None:
    config = load_project_config(ROOT)
    assert set(config.levels["scheduled"].checks) == {
        *SPLIT_SUITES,
        "semgrep-assertion-baseline",
    }
    assert config.levels["scheduled-coverage"].checks == ("coverage-map",)


def test_frontend_e2e_runs_after_build_at_phase_verify() -> None:
    config = load_project_config(ROOT)
    order = config.levels["phase"].checks
    assert order.index("frontend-install") < order.index("frontend-build")
    assert order.index("frontend-build") < order.index("frontend-e2e")
    assert order.index("frontend-build") < order.index("test-packaging")
    assert order.index("frontend-install") < order.index("frontend-install-chromium")
    assert order.index("frontend-install-chromium") < order.index("frontend-e2e")
    assert order.index("frontend-build") < order.index("wheel-smoke")
    for prerequisite in ("frontend-install", "frontend-build"):
        assert set(config.checks["wheel-smoke"].scope) <= set(config.checks[prerequisite].scope)
        assert set(config.checks["test-packaging"].scope) <= set(config.checks[prerequisite].scope)
    assert config.checks["frontend-install"].scope == config.checks["frontend-build"].scope
    assert config.checks["frontend-install-chromium"].scope == config.checks["frontend-e2e"].scope
    check = config.checks["frontend-e2e"]
    assert check.command == "npm run e2e"
    assert check.cwd == "dashboard/frontend"
    assert check.scope == ("dashboard/frontend/**", "dashboard/backend/**")


def test_canon_validate_runs_only_at_phase_verify() -> None:
    config = load_project_config(ROOT)
    check = config.checks["canon-validate"]
    assert check.command == "uv run --extra turso canon --read-only validate"
    assert check.scope == (".canon/**", "orchestra/canon/**", "orchestra/*/schemas/**")
    assert [level.trigger for level in config.levels.values() if check.id in level.checks] == [
        "phase-verify"
    ]


def test_python_policy_runs_at_phase_verify_and_land() -> None:
    config = load_project_config(ROOT)
    check = config.checks["python-policy"]
    assert check.command == "uv run python scripts/check_lint_config.py"
    assert check.id in config.levels["phase"].checks
    assert check.id in config.levels["land"].checks


def test_suppression_reasons_runs_at_phase_verify_and_land() -> None:
    config = load_project_config(ROOT)
    check = config.checks["suppression-reasons"]
    assert check.command == "uv run python scripts/check_suppression_reasons.py"
    assert check.id in config.levels["phase"].checks
    assert check.id in config.levels["land"].checks


def test_split_python_suites_cover_the_catalog_and_coverage_map() -> None:
    config = load_project_config(ROOT)
    assert "test-orchestra" not in config.checks
    for name in ("phase", "scheduled"):
        assert SPLIT_SUITES.keys() <= set(config.levels[name].checks)
    impacted = config.verify_config["test-impacted"]
    assert isinstance(impacted, dict)
    full_suite = impacted["full_suite"]
    batches = impacted["batches"]
    assert isinstance(full_suite, list)
    assert set(full_suite) == PYTHON_SUITES - {"test-guards"}
    assert set(full_suite) <= set(config.ci.checks)
    assert impacted["suite_wide"] == ["tests/config/**", "tests/conductor/test_repo_catalog.py"]
    assert config.checks["test-impacted"].cache
    assert config.deliver.builder_checks == ("test-guards",)
    assert isinstance(batches, list)
    assert impacted["always"] == ["tests/guards/**", "tests/deliver/test_deliver_guard.py"]
    assert sorted(
        path
        for batch in batches
        if isinstance(batch, list)
        for path in batch
        if isinstance(path, str) and path.startswith("tests/")
    ) == sorted(
        str(path.relative_to(ROOT))
        for path in {item.parent for item in (ROOT / "tests").glob("*/test_*.py")}
    )
    for id, (dimension, fidelity, dirs) in SPLIT_SUITES.items():
        check = config.checks[id]
        assert (check.dimension, check.fidelity) == (dimension, fidelity)
        assert check.cache == (id != "test-integration")
        assert {"uv", "git"} <= set(check.tools)
        assert check.command is not None
        assert check.command.split()[-len(dirs) :] == [f"tests/{directory}" for directory in dirs]
        suite_paths = [f"tests/{directory}/test_new.py" for directory in dirs]
        assert paths_in_scope(check.scope, suite_paths) == suite_paths


def test_phase_verify_leaves_the_full_suite_to_ci() -> None:
    config = load_project_config(ROOT)
    gates = {item.check.id: item.gate for item in select_checks(config, "phase-verify")}
    assert config.verification.full_suite == "ci"
    assert gates.keys() & PYTHON_SUITES == {"test-guards"}
    assert gates["test-impacted"] == "block"


def _scoped_checks(trigger: str, path: str) -> set[str]:
    config = load_project_config(ROOT)
    every_suite = replace(config, verification=replace(config.verification, full_suite="local"))
    return {
        selected.check.id
        for selected in select_checks(every_suite, trigger)
        if selected.check.scope and paths_in_scope(selected.check.scope, [path])
    }


def test_frontend_diff_selects_browser_and_dashboard_checks() -> None:
    assert _scoped_checks("phase-verify", "dashboard/frontend/src/App.svelte") == {
        "frontend-install",
        "frontend-build",
        "frontend-e2e",
        "frontend-capture",
        "frontend-lint",
        "frontend-check",
        "frontend-test",
        "frontend-install-chromium",
        "wheel-smoke",
        "test-guards",
        "test-dashboard",
        "test-integration",
        "test-packaging",
    }


def test_skills_and_docs_diffs_skip_unrelated_checks() -> None:
    assert _scoped_checks("phase-verify", "skills/deliver/SKILL.md") == {
        "test-guards",
        "test-deliver",
        "frontend-install",
        "frontend-build",
        "wheel-smoke",
        "test-skills",
        "test-installer",
        "test-integration",
        "test-packaging",
    }
    assert _scoped_checks("phase-verify", "DESIGN.md") == {"test-guards"}


def test_installer_package_diff_selects_its_consumers() -> None:
    assert _scoped_checks("phase-verify", "installer/agents.py") == {
        "python-policy",
        "suppression-reasons",
        "import-boundaries",
        "installer-agents",
        "frontend-install",
        "frontend-build",
        "wheel-smoke",
        "test-guards",
        "test-stage-views",
        "test-installer",
        "test-integration",
        "test-packaging",
    }


def test_live_repository_inputs_select_their_consuming_suites() -> None:
    assert {"test-dashboard", "test-installer"} <= _scoped_checks("phase-verify", "README.md")
    assert {"test-skills", "test-conductor"} <= _scoped_checks("phase-verify", "docs/workflow.md")
    assert "test-conductor" in _scoped_checks("phase-verify", "docs/verification.md")
    for path in ("docs/cli.md", "docs/install.md"):
        assert "test-installer" in _scoped_checks("phase-verify", path)
    assert "python-policy" in _scoped_checks("phase-verify", ".basedpyright/baseline.json")
    assert "python-policy" in _scoped_checks(
        "phase-verify", "orchestra/conductor/.basedpyright/baseline.json"
    )
    assert {"test-canon", "test-config", "test-tuner"} <= _scoped_checks(
        "phase-verify", ".github/workflows/ci.yml"
    )
    assert "test-canon" in _scoped_checks("phase-verify", "examples/third-party-plugins/README.md")
    for path in ("docs/plugins.md", "examples/third-party-plugins/pyproject.toml"):
        assert "test-installer" in _scoped_checks("phase-verify", path)
    assert "test-stage-views" in _scoped_checks(
        "phase-verify", "skills/analyze-sessions/targets.md"
    )


def test_catalog_scopes_checks_at_phase_verify() -> None:
    assert "frontend-lint" in _scoped_checks("phase-verify", "dashboard/frontend/biome.json")
    assert "frontend-lint" not in _scoped_checks("phase-verify", "dashboard/backend/app.py")
    assert "installer-agents" in _scoped_checks("phase-verify", "agents/reviewer.prompt.md")
    assert "plugin-names" in _scoped_checks("phase-verify", ".cursor-plugin/plugin.json")
    assert "canon-schema-snapshots" in _scoped_checks(
        "phase-verify", "orchestra/score/schemas/work.json"
    )
    assert "wheel-smoke" in _scoped_checks("phase-verify", "hosts/claude/hooks/hooks.json")
    assert "test-stage-views" in _scoped_checks("phase-verify", "hosts/cursor/hooks.json")
    assert "semgrep-test-assertions" in _scoped_checks(
        "phase-verify", ".semgrep/tests/assertions/new.py"
    )
    assert "semgrep-test-blocking" not in _scoped_checks(
        "phase-verify", ".semgrep/tests/assertions/new.py"
    )


def test_packaging_suite_runs_pytest_without_building_the_frontend() -> None:
    config = load_project_config(ROOT)
    command = config.checks["test-packaging"].command
    assert command == (
        "uv run pytest -q -p no:cacheprovider -n auto --durations=0 --durations-min=1 tests/packaging"
    )
    assert {"node", "npm"} <= set(config.checks["test-packaging"].tools)
    selected = _scoped_checks("phase-verify", "tests/packaging/test_wheel_smoke.py")
    assert {"frontend-install", "frontend-build", "test-packaging"} <= selected
    assert "frontend-lint" not in selected


def test_frontend_build_covers_every_packaging_scope_path() -> None:
    config = load_project_config(ROOT)
    assert set(config.checks["test-packaging"].scope) <= set(config.checks["frontend-build"].scope)
    assert config.checks["frontend-install"].scope == config.checks["frontend-build"].scope
    for path in ("orchestra.toml", ".canon/x", "pytest.ini", "install.sh"):
        selected = _scoped_checks("phase-verify", path)
        assert {"frontend-install", "frontend-build", "test-packaging"} <= selected


def test_session_diff_selects_consumers_without_selecting_canon_validation() -> None:
    selected = _scoped_checks("phase-verify", "orchestra/sessions/new.py")
    assert {
        "test-stage-views",
        "test-skills",
        "test-contracts",
        "test-composer",
        "test-integration",
    } <= selected
    assert not {"test-evals", "canon-validate", "frontend-e2e"} & selected


def test_python_checks_run_through_uv() -> None:
    config = load_project_config(ROOT)
    bare = [
        check.command
        for check in config.checks.values()
        if check.command is not None and check.command.startswith(("python3 ", "python "))
    ]
    assert not bare


def test_frontend_capture_follows_e2e_only_at_phase_verify() -> None:
    config = load_project_config(ROOT)
    capture = config.checks["frontend-capture"]
    assert not capture.cache
    assert (
        next(
            selected.gate
            for selected in select_checks(config, "phase-verify")
            if selected.check.id == capture.id
        )
        == "block"
    )
    assert capture.command == "npm run capture"
    assert capture.cwd == "dashboard/frontend"
    assert capture.scope == config.checks["frontend-e2e"].scope
    order = config.levels["phase"].checks
    assert order[order.index("frontend-e2e") + 1] == capture.id
    assert [level.trigger for level in config.levels.values() if capture.id in level.checks] == [
        "phase-verify"
    ]

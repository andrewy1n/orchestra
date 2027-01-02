"""Required project config loading and commit-pinned runner argv."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from orchestra.config.project_config import (
    DEFAULT_DOMAIN_PROFILES,
    DEFAULT_EXECUTOR_SETTINGS,
    DEFAULT_LONE_TASK_INLINE_MINUTES,
    DEFAULT_RUNNER,
    LevelSpec,
    ProjectConfigError,
    effective_disposition,
    effective_gate,
    executor_settings_at,
    load_project_config,
    load_project_config_at_revision,
)


def _config_text(
    runner: tuple[str, ...] = DEFAULT_RUNNER,
    *,
    small_wave_budget_minutes: int | None = None,
) -> str:
    text = f"[verify.unit]\nrunner = {json.dumps(runner)}\n"
    if small_wave_budget_minutes is not None:
        text += f"\n[execute]\nsmall_wave_budget_minutes = {small_wave_budget_minutes}\n"
    return text


def test_small_wave_budget_defaults_to_fifteen_minutes(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(_config_text(), encoding="utf-8")

    assert load_project_config(tmp_path).small_wave_budget_minutes == 15


def test_small_wave_budget_loads_from_execute_config(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(
        _config_text(small_wave_budget_minutes=24), encoding="utf-8"
    )

    assert load_project_config(tmp_path).small_wave_budget_minutes == 24


@pytest.mark.parametrize("value", ["true", "-1", "1.5", '"15"'])
def test_invalid_small_wave_budget_is_rejected(tmp_path: Path, value: str) -> None:
    (tmp_path / "orchestra.toml").write_text(
        _config_text() + f"\n[execute]\nsmall_wave_budget_minutes = {value}\n",
        encoding="utf-8",
    )

    with pytest.raises(ProjectConfigError, match="small_wave_budget_minutes"):
        load_project_config(tmp_path)


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _init_repo(root: Path) -> None:
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "test")


def _commit(root: Path, message: str) -> str:
    _git(root, "add", "orchestra.toml")
    _git(root, "commit", "-qm", message)
    return _git(root, "rev-parse", "HEAD")


def test_missing_config_fails_clearly(tmp_path: Path) -> None:
    with pytest.raises(ProjectConfigError, match="required project config is missing"):
        load_project_config(tmp_path)


def test_malformed_toml_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text("[verify\n", encoding="utf-8")
    with pytest.raises(ProjectConfigError, match="invalid TOML"):
        load_project_config(tmp_path)


def test_plugin_parameters_are_read_from_scope_tables(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(
        f"[verify.unit]\nrunner = {json.dumps(DEFAULT_RUNNER)}\n\n"
        '[verify.external]\nendpoint = "https://example.test"\n\n'
        '[land]\nadapter = "external-land"\nmerge = "human"\n'
        '[land.config]\nregion = "west"\n[land.config.labels]\nteam = "a"\n',
        encoding="utf-8",
    )

    config = load_project_config(tmp_path)

    assert config.verify_config["external"] == {"endpoint": "https://example.test"}
    assert config.land_adapter == "external-land"
    assert config.land_config == {"region": "west", "labels": {"team": "a"}}


def test_unit_runner_is_required_for_each_project_config(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(
        '[verify.replay]\ntechnique = "unit"\n', encoding="utf-8"
    )

    with pytest.raises(ProjectConfigError, match=r"verify\.unit"):
        load_project_config(tmp_path)


def test_replay_technique_is_selected_from_project_config(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(
        f"[verify.unit]\nrunner = {json.dumps(DEFAULT_RUNNER)}\n"
        '[verify.replay]\ntechnique = "replay-external"\n',
        encoding="utf-8",
    )

    assert load_project_config(tmp_path).replay_technique == "replay-external"


def test_runner_argv_is_loaded_from_requested_commit(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _init_repo(root)
    first_runner = ("python3", "-m", "pytest", "--first", "{tests}", "--junitxml={report}")
    (root / "orchestra.toml").write_text(_config_text(first_runner), encoding="utf-8")
    first = _commit(root, "first runner")
    second_runner = ("uv", "run", "pytest", "--second", "{tests}", "--junitxml={report}")
    (root / "orchestra.toml").write_text(_config_text(second_runner), encoding="utf-8")
    second = _commit(root, "second runner")
    (root / "orchestra.toml").write_text(
        _config_text(("pytest", "--dirty", "{tests}", "--junitxml={report}")),
        encoding="utf-8",
    )

    assert load_project_config_at_revision(root, first).runner == first_runner
    assert load_project_config_at_revision(root, second).runner == second_runner
    assert load_project_config(root).runner == (
        "pytest",
        "--dirty",
        "{tests}",
        "--junitxml={report}",
    )


def test_an_undecodable_git_read_raises_project_config_error(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _init_repo(root)
    (root / "orchestra.toml").write_bytes(_config_text().encode("utf-8") + b"\n# \xff\n")
    commit = _commit(root, "config")
    (root / "orchestra.toml").write_text(_config_text(), encoding="utf-8")
    _commit(root, "valid")

    with pytest.raises(ProjectConfigError, match="cannot decode"):
        load_project_config_at_revision(root, commit)


def test_lone_task_inline_minutes_defaults_to_constant(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(_config_text(), encoding="utf-8")

    assert (
        load_project_config(tmp_path).lone_task_inline_minutes == DEFAULT_LONE_TASK_INLINE_MINUTES
    )


def test_lone_task_inline_minutes_loads_from_execute_config(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(
        _config_text() + "\n[execute]\nlone_task_inline_minutes = 5\n", encoding="utf-8"
    )

    assert load_project_config(tmp_path).lone_task_inline_minutes == 5


@pytest.mark.parametrize("value", ["true", "-1", "1.5", '"10"'])
def test_lone_task_inline_minutes_invalid_value_is_rejected(tmp_path: Path, value: str) -> None:
    (tmp_path / "orchestra.toml").write_text(
        _config_text() + f"\n[execute]\nlone_task_inline_minutes = {value}\n",
        encoding="utf-8",
    )

    with pytest.raises(ProjectConfigError, match="lone_task_inline_minutes"):
        load_project_config(tmp_path)


def test_executor_settings_at_gives_defaults_when_config_is_missing(tmp_path: Path) -> None:
    assert executor_settings_at(tmp_path) == DEFAULT_EXECUTOR_SETTINGS


def test_executor_settings_at_reads_both_thresholds(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(
        _config_text()
        + "\n[execute]\nsmall_wave_budget_minutes = 7\nlone_task_inline_minutes = 5\n",
        encoding="utf-8",
    )

    settings = executor_settings_at(tmp_path)

    assert (settings.small_wave_budget_minutes, settings.lone_task_inline_minutes) == (7, 5)


def test_executor_settings_at_rejects_an_invalid_config(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(
        _config_text() + "\n[execute]\nlone_task_inline_minutes = -1\n", encoding="utf-8"
    )

    with pytest.raises(ProjectConfigError, match="lone_task_inline_minutes"):
        executor_settings_at(tmp_path)


def test_trust_surface_defaults_to_orchestra_toml(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(_config_text(), encoding="utf-8")

    config = load_project_config(tmp_path)

    assert config.trust_surface_paths == ("orchestra.toml",)


def test_trust_surface_parses_paths_and_always_includes_orchestra_toml(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(
        _config_text()
        + '\n[verification.trust_surface]\npaths = ["pyproject.toml", ".semgrep/**", "pyproject.toml"]\n',
        encoding="utf-8",
    )

    config = load_project_config(tmp_path)

    assert config.trust_surface_paths == ("pyproject.toml", ".semgrep/**", "orchestra.toml")


@pytest.mark.parametrize(
    "snippet",
    [
        "[verification]\n",
        "[verification]\nother = 1\n",
        '[verification]\ntrust_surface = "bad"\n',
        "[verification.trust_surface]\nother = 1\n",
        '[verification.trust_surface]\npaths = "orchestra.toml"\n',
        '[verification.trust_surface]\npaths = ["", "pyproject.toml"]\n',
    ],
)
def test_trust_surface_validation_and_empty_table(tmp_path: Path, snippet: str) -> None:
    (tmp_path / "orchestra.toml").write_text(_config_text() + "\n" + snippet, encoding="utf-8")
    if snippet in {"[verification]\n"}:
        assert load_project_config(tmp_path).trust_surface_paths == ("orchestra.toml",)
    else:
        with pytest.raises(ProjectConfigError):
            load_project_config(tmp_path)


def test_check_semantics_infer_defaults_from_legacy_kind_and_gate(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(
        _config_text()
        + '\n[checks.s]\nkind = "static"\ncommand = "true"\n'
        + '[checks.d]\nkind = "dynamic"\ncommand = "true"\ngate = "advise"\n'
        + '[checks.r]\nkind = "review"\nplugin = "review"\n'
        + '[checks.h]\nkind = "human"\ncommand = "true"\n',
        encoding="utf-8",
    )

    config = load_project_config(tmp_path)

    assert (config.checks["s"].dimension, config.checks["s"].fidelity) == ("architecture", "static")
    assert effective_disposition(config.checks["s"]) == "block"
    assert (config.checks["d"].dimension, config.checks["d"].fidelity) == ("regression", "unit")
    assert effective_disposition(config.checks["d"]) == "advise"
    assert (config.checks["r"].dimension, config.checks["r"].fidelity) == ("behavior", "judgment")
    assert effective_disposition(config.checks["r"]) == "block"
    assert (config.checks["h"].dimension, config.checks["h"].fidelity) == ("behavior", "judgment")
    assert effective_disposition(config.checks["h"]) == "block"
    assert effective_gate(config.checks["h"], LevelSpec("l", "phase-verify", 60, ("h",))) == "block"
    assert (
        effective_gate(
            config.checks["h"], LevelSpec("l", "phase-verify", 60, ("h",), gate="advise")
        )
        == "advise"
    )
    assert (
        effective_disposition(
            config.checks["d"], LevelSpec("l", "phase-verify", 60, ("d",), gate="block")
        )
        == "advise"
    )
    assert (
        effective_gate(config.checks["d"], LevelSpec("l", "phase-verify", 60, ("d",), gate="block"))
        == "advise"
    )
    assert (
        effective_gate(config.checks["r"], LevelSpec("l", "phase-verify", 60, ("r",), gate="block"))
        == "block"
    )
    assert (
        effective_disposition(
            config.checks["r"], LevelSpec("l", "phase-verify", 60, ("r",), gate="advise")
        )
        == "advise"
    )


def test_check_explicit_metadata_and_surfaces_are_validated(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(
        _config_text()
        + '\n[checks.api_edge]\nkind = "dynamic"\ncommand = "true"\n'
        + 'dimension = "boundary"\nfidelity = "boundary"\ndisposition = "surface"\n'
        + 'surfaces = ["payments-api"]\n',
        encoding="utf-8",
    )

    check = load_project_config(tmp_path).checks["api_edge"]

    assert check.dimension == "boundary"
    assert check.fidelity == "boundary"
    assert check.disposition == "surface"
    assert check.surfaces == ("payments-api",)


@pytest.mark.parametrize(
    ("extra", "match"),
    [
        ('dimension = "bogus"\n', "dimension"),
        ('fidelity = "bogus"\n', "fidelity"),
        ('disposition = "bogus"\n', "disposition"),
        ('disposition = "surface"\ngate = "block"\n', "conflicting"),
        ('disposition = "block"\ngate = "advise"\n', "conflicting"),
        ('surfaces = [""]\n', "surfaces"),
    ],
)
def test_check_invalid_metadata_raises_project_config_error(
    tmp_path: Path, extra: str, match: str
) -> None:
    (tmp_path / "orchestra.toml").write_text(
        _config_text() + f'\n[checks.bad]\nkind = "static"\ncommand = "true"\n{extra}',
        encoding="utf-8",
    )

    with pytest.raises(ProjectConfigError, match=match):
        load_project_config(tmp_path)


def test_verification_domains_merge_overrides_with_defaults(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(
        _config_text()
        + '\n[verification.domains.api-data]\nexpected_dimensions = ["behavior", "boundary", "meta"]\n',
        encoding="utf-8",
    )

    config = load_project_config(tmp_path)

    assert config.expected_dimensions("api-data") == ("behavior", "boundary", "meta")
    assert config.expected_dimensions("guard-security") == DEFAULT_DOMAIN_PROFILES["guard-security"]
    with pytest.raises(ProjectConfigError, match="unknown verification domain"):
        config.expected_dimensions("unknown")


def test_invalid_verification_domain_dimension_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(
        _config_text() + '\n[verification.domains.api-data]\nexpected_dimensions = ["nope"]\n',
        encoding="utf-8",
    )

    with pytest.raises(ProjectConfigError, match="expected_dimensions"):
        load_project_config(tmp_path)


def test_root_repo_orchestra_toml_loads_with_annotated_checks() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    config = load_project_config(repo_root)

    assert config.checks["ruff-check"].dimension == "architecture"
    assert config.checks["semgrep-scan"].dimension == "invariant"
    assert config.checks["semgrep-test-assertions"].dimension == "meta"
    assert config.checks["test-integration"].fidelity == "system"
    assert config.checks["review"].disposition == "block"


@pytest.mark.parametrize("value", ['""', '"  "', "true", "3", '["fetch"]'])
def test_invalid_check_refresh_is_rejected(tmp_path: Path, value: str) -> None:
    (tmp_path / "orchestra.toml").write_text(
        _config_text()
        + f'\n[checks.tests]\nkind = "static"\ncommand = "true"\nrefresh = {value}\n',
        encoding="utf-8",
    )

    with pytest.raises(
        ProjectConfigError, match=r"checks\.tests\.refresh must be a non-empty string"
    ):
        load_project_config(tmp_path)


def test_worktree_setup_defaults_to_none(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(_config_text(), encoding="utf-8")

    assert load_project_config(tmp_path).deliver.worktree_setup is None


def test_worktree_setup_loads_from_deliver_config(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(
        _config_text() + '\n[deliver]\nworktree_setup = "make build"\n', encoding="utf-8"
    )

    assert load_project_config(tmp_path).deliver.worktree_setup == "make build"


@pytest.mark.parametrize("value", ['""', '"  "', "1", "true"])
def test_invalid_worktree_setup_is_rejected(tmp_path: Path, value: str) -> None:
    (tmp_path / "orchestra.toml").write_text(
        _config_text() + f"\n[deliver]\nworktree_setup = {value}\n", encoding="utf-8"
    )

    with pytest.raises(ProjectConfigError, match=r"deliver\.worktree_setup"):
        load_project_config(tmp_path)


def test_verification_test_paths_defaults_to_tests_python_files(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(_config_text(), encoding="utf-8")

    assert load_project_config(tmp_path).verification.test_paths == ("tests/**/*.py",)


def test_verification_test_paths_loads_a_list_of_patterns(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(
        _config_text() + '\n[verification]\ntest_paths = ["tests/**/*.py", "src/**/*.test.ts"]\n',
        encoding="utf-8",
    )

    assert load_project_config(tmp_path).verification.test_paths == (
        "tests/**/*.py",
        "src/**/*.test.ts",
    )


@pytest.mark.parametrize(
    "value",
    [
        '"tests/**/*.py"',
        "[1]",
        "[true]",
        "[]",
        '[""]',
        '["/tests/**/*.py"]',
        '["tests/../*.py"]',
        '["tests\\\\*.py"]',
        '["tests/[ab].py"]',
        '["tests/{a,b}.py"]',
        '["tests/a**/test_*.py"]',
    ],
)
def test_invalid_verification_test_paths_are_rejected(tmp_path: Path, value: str) -> None:
    (tmp_path / "orchestra.toml").write_text(
        _config_text() + f"\n[verification]\ntest_paths = {value}\n",
        encoding="utf-8",
    )

    with pytest.raises(ProjectConfigError, match=r"verification\.test_paths"):
        load_project_config(tmp_path)

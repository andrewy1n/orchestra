from pathlib import Path

import pytest

from orchestra.config import project_config
from orchestra.config.project_config import (
    ProjectConfigError,
    effective_gate,
    load_project_config,
)
from orchestra.tuner.catalog.select import select_checks

BASE = """
[verify.unit]
runner = ["pytest", "{tests}", "{report}"]
"""


def load(tmp_path: Path, extra: str) -> project_config.ProjectConfig:
    (tmp_path / "orchestra.toml").write_text(BASE + extra, encoding="utf-8")
    return load_project_config(tmp_path)


def fails(tmp_path: Path, extra: str, message: str) -> None:
    with pytest.raises(ProjectConfigError, match=message):
        load(tmp_path, extra)


def test_checks_table_declares_each_check_by_id(tmp_path: Path) -> None:
    config = load(
        tmp_path,
        """
[checks.lint]
kind = "static"
command = "ruff check ."
[checks.types]
kind = "static"
command = "basedpyright"
""",
    )
    assert set(config.checks) == {"lint", "types"}
    assert config.checks["lint"].id == "lint"
    assert config.checks["lint"].command == "ruff check ."


@pytest.mark.parametrize("kind", ["static", "dynamic", "review", "human"])
def test_check_kind_accepts_each_kind(tmp_path: Path, kind: str) -> None:
    config = load(tmp_path, f'[checks.c]\nkind = "{kind}"\ncommand = "true"\n')
    assert config.checks["c"].kind == kind


def test_check_kind_rejects_unknown_kind(tmp_path: Path) -> None:
    fails(tmp_path, '[checks.c]\nkind = "magic"\ncommand = "true"\n', "magic")


def test_command_xor_plugin_accepts_command(tmp_path: Path) -> None:
    config = load(tmp_path, '[checks.c]\nkind = "static"\ncommand = "true"\n')
    assert config.checks["c"].command == "true"
    assert config.checks["c"].plugin is None


def test_command_xor_plugin_accepts_plugin(tmp_path: Path) -> None:
    config = load(tmp_path, '[checks.c]\nkind = "dynamic"\nplugin = "unit"\n')
    assert config.checks["c"].plugin == "unit"
    assert config.checks["c"].command is None


def test_check_cwd_is_kept_relative_to_repo_root(tmp_path: Path) -> None:
    config = load(
        tmp_path,
        '[checks.c]\nkind = "static"\ncommand = "true"\ncwd = "dashboard/frontend"\n',
    )
    assert config.checks["c"].cwd == "dashboard/frontend"


def test_check_cwd_defaults_to_none(tmp_path: Path) -> None:
    config = load(tmp_path, '[checks.c]\nkind = "static"\ncommand = "true"\n')
    assert config.checks["c"].cwd is None


def test_check_timeout_default_is_1800(tmp_path: Path) -> None:
    config = load(tmp_path, '[checks.c]\nkind = "static"\ncommand = "true"\n')
    assert config.checks["c"].timeout == 1800


def test_check_timeout_default_is_overridable(tmp_path: Path) -> None:
    config = load(tmp_path, '[checks.c]\nkind = "static"\ncommand = "true"\ntimeout = 60\n')
    assert config.checks["c"].timeout == 60


@pytest.mark.parametrize("gate", ["block", "advise"])
def test_check_gate_accepts_block_and_advise(tmp_path: Path, gate: str) -> None:
    config = load(tmp_path, f'[checks.c]\nkind = "static"\ncommand = "true"\ngate = "{gate}"\n')
    assert config.checks["c"].gate == gate


def test_check_gate_rejects_other_values(tmp_path: Path) -> None:
    fails(
        tmp_path,
        '[checks.c]\nkind = "static"\ncommand = "true"\ngate = "maybe"\n',
        "maybe",
    )


LEVEL_CHECK = '[checks.c]\nkind = "static"\ncommand = "true"\n'


def test_level_shape_has_trigger_budget_and_checks(tmp_path: Path) -> None:
    config = load(
        tmp_path,
        LEVEL_CHECK + '[levels.task]\ntrigger = "task-close"\nbudget = 120\nchecks = ["c"]\n',
    )
    level = config.levels["task"]
    assert level.name == "task"
    assert level.trigger == "task-close"
    assert level.budget == 120
    assert level.checks == ("c",)


def test_level_trigger_is_kept(tmp_path: Path) -> None:
    config = load(
        tmp_path,
        LEVEL_CHECK + '[levels.l]\ntrigger = "land"\nbudget = 5\nchecks = ["c"]\n',
    )
    assert config.levels["l"].trigger == "land"


def test_level_gate_default_is_read(tmp_path: Path) -> None:
    config = load(
        tmp_path,
        LEVEL_CHECK + '[levels.l]\ntrigger = "land"\nbudget = 5\nchecks = ["c"]\ngate = "advise"\n',
    )
    assert config.levels["l"].gate == "advise"


def test_trigger_set_is_the_seven_fixed_triggers() -> None:
    assert project_config.TRIGGERS == (
        "edit",
        "commit",
        "task-close",
        "phase-verify",
        "land",
        "post-merge",
        "schedule",
    )


def test_gate_precedence_check_overrides_level_over_block(tmp_path: Path) -> None:
    config = load(
        tmp_path,
        """
[checks.a]
kind = "static"
command = "true"
gate = "block"
[checks.b]
kind = "static"
command = "true"
[checks.d]
kind = "static"
command = "true"
[levels.adv]
trigger = "phase-verify"
budget = 10
gate = "advise"
checks = ["a", "b"]
[levels.plain]
trigger = "land"
budget = 10
checks = ["d"]
""",
    )
    assert config.checks["a"].gate == "block"
    assert config.checks["b"].gate is None
    assert config.levels["adv"].gate == "advise"
    assert config.levels["plain"].gate is None
    assert config.levels["adv"].checks == ("a", "b")


def test_unknown_check_in_level_names_the_check(tmp_path: Path) -> None:
    fails(
        tmp_path,
        '[levels.l]\ntrigger = "land"\nbudget = 5\nchecks = ["ghost"]\n',
        "ghost",
    )


def test_unknown_trigger_names_the_value(tmp_path: Path) -> None:
    fails(
        tmp_path,
        LEVEL_CHECK + '[levels.l]\ntrigger = "sometime"\nbudget = 5\nchecks = ["c"]\n',
        "sometime",
    )


def test_both_or_neither_command_and_plugin_fails(tmp_path: Path) -> None:
    fails(
        tmp_path,
        '[checks.c]\nkind = "static"\ncommand = "true"\nplugin = "unit"\n',
        "command and a plugin",
    )
    fails(tmp_path, '[checks.c]\nkind = "static"\n', "neither")


def test_missing_plugin_fails_naming_the_plugin(tmp_path: Path) -> None:
    fails(
        tmp_path,
        '[checks.c]\nkind = "dynamic"\nplugin = "not-installed-plugin"\n',
        "not-installed-plugin",
    )


def test_non_positive_timeout_fails(tmp_path: Path) -> None:
    fails(
        tmp_path,
        '[checks.c]\nkind = "static"\ncommand = "true"\ntimeout = 0\n',
        "timeout",
    )


def test_non_positive_budget_fails(tmp_path: Path) -> None:
    fails(
        tmp_path,
        LEVEL_CHECK + '[levels.l]\ntrigger = "land"\nbudget = 0\nchecks = ["c"]\n',
        "budget",
    )


def test_gate_precedence_resolves_check_then_level_then_block(tmp_path: Path) -> None:
    config = load(
        tmp_path,
        """
[checks.a]
kind = "static"
command = "true"
gate = "block"
[checks.b]
kind = "static"
command = "true"
[levels.adv]
trigger = "phase-verify"
budget = 10
gate = "advise"
checks = ["a", "b"]
[levels.plain]
trigger = "land"
budget = 10
checks = ["b"]
""",
    )
    adv, plain = config.levels["adv"], config.levels["plain"]
    assert effective_gate(config.checks["a"], adv) == "block"
    assert effective_gate(config.checks["b"], adv) == "advise"
    assert effective_gate(config.checks["b"], plain) == "block"


def test_ci_table_parses_workflow_python_and_only(tmp_path: Path) -> None:
    config = load(
        tmp_path,
        """
[ci]
workflow = ".github/workflows/ci.yml"
python = "3.12"
[[ci.only]]
run = "deploy"
reason = "needs secrets"
""",
    )
    assert config.ci.workflow == ".github/workflows/ci.yml"
    assert config.ci.python == "3.12"
    assert config.ci.only[0].run == "deploy"
    assert config.ci.only[0].reason == "needs secrets"


UNIT = '[verify.unit]\nrunner = ["pytest", "{tests}", "{report}"]\n'


@pytest.mark.parametrize(
    ("section", "text"),
    [
        ("verify.stages", '[verify.stages]\ntask = ["unit"]\n' + UNIT),
        ("suite", '[suite]\nrunner = ["pytest"]\n' + UNIT),
        ("land.checks", '[land]\nchecks = "land-checks.toml"\n' + UNIT),
    ],
)
def test_old_sections_rejected(tmp_path: Path, section: str, text: str) -> None:
    (tmp_path / "orchestra.toml").write_text(text, encoding="utf-8")
    with pytest.raises(ProjectConfigError) as raised:
        load_project_config(tmp_path)
    message = str(raised.value)
    assert section in message
    assert "[checks]" in message
    assert "[levels]" in message


SARIF_CHECK = '[checks.c]\nkind = "static"\ncommand = "scan --sarif-output {sarif}"\n'


def test_sarif_check_declares_its_output_path(tmp_path: Path) -> None:
    config = load(tmp_path, SARIF_CHECK + "sarif = true\nok_exit_codes = [0, 1]\n")
    assert config.checks["c"].sarif is True


def test_sarif_defaults_to_off_with_exit_codes_zero_and_one(tmp_path: Path) -> None:
    check = load(tmp_path, LEVEL_CHECK).checks["c"]
    assert check.sarif is False
    assert check.ok_exit_codes == (0, 1)


def test_sarif_check_keeps_declared_ok_exit_codes(tmp_path: Path) -> None:
    config = load(tmp_path, SARIF_CHECK + "sarif = true\nok_exit_codes = [0, 2, 3]\n")
    assert config.checks["c"].ok_exit_codes == (0, 2, 3)


@pytest.mark.parametrize("value", ['"yes"', "1"])
def test_sarif_must_be_a_boolean(tmp_path: Path, value: str) -> None:
    fails(tmp_path, SARIF_CHECK + f"sarif = {value}\n", r"checks\.c\.sarif must be a boolean")


def test_sarif_command_needs_the_sarif_placeholder(tmp_path: Path) -> None:
    fails(tmp_path, LEVEL_CHECK + "sarif = true\n", r"\{sarif\}")


def test_sarif_rejects_a_plugin_check(tmp_path: Path) -> None:
    fails(
        tmp_path,
        '[checks.c]\nkind = "dynamic"\nplugin = "unit"\nsarif = true\n',
        r"checks\.c.*sarif.*plugin",
    )


@pytest.mark.parametrize("declared", ["", "sarif = false\n"])
def test_sarif_placeholder_without_sarif_is_rejected(tmp_path: Path, declared: str) -> None:
    fails(tmp_path, SARIF_CHECK + declared, r"\{sarif\}")


@pytest.mark.parametrize("declared", ["", "sarif = false\n"])
def test_ok_exit_codes_without_sarif_is_rejected(tmp_path: Path, declared: str) -> None:
    fails(tmp_path, LEVEL_CHECK + declared + "ok_exit_codes = [0]\n", "ok_exit_codes.*sarif")


@pytest.mark.parametrize("value", ['["0"]', "[0, 1.5]", "[true]", "0", '"0"'])
def test_sarif_ok_exit_codes_must_be_integers(tmp_path: Path, value: str) -> None:
    fails(
        tmp_path,
        SARIF_CHECK + f"sarif = true\nok_exit_codes = {value}\n",
        r"checks\.c\.ok_exit_codes must be an array of integers",
    )


_SUITE_MODE = """
[verify.test-impacted]
full_suite = ["suite"]
[checks.suite]
kind = "dynamic"
command = "true"
[checks.lint]
kind = "static"
command = "true"
"""
_IMPACTED = '[checks.test-impacted]\nkind = "dynamic"\nplugin = "test-impacted"\n'
_EVIDENCE = '[merge_evidence]\nadapter = "github-actions"\n'
_CI = '[ci]\nchecks = ["suite"]\n'
_PHASE = '[levels.phase]\ntrigger = "phase-verify"\nbudget = 60\nchecks = ["lint", "suite"]\n'


def _mode(value: str) -> str:
    return f'[verification]\nfull_suite = "{value}"\n'


def _phase_selection(config: project_config.ProjectConfig) -> list[tuple[str, str]]:
    return [(item.check.id, item.gate) for item in select_checks(config, "phase-verify")]


def test_ci_mode_puts_a_blocking_test_impacted_in_place_of_the_suites(tmp_path: Path) -> None:
    config = load(tmp_path, _SUITE_MODE + _IMPACTED + _EVIDENCE + _CI + _PHASE + _mode("ci"))

    assert _phase_selection(config) == [("lint", "block"), ("test-impacted", "block")]
    assert select_checks(config, "phase-verify")[1].levels == ("phase",)


@pytest.mark.parametrize("mode", [_mode("local"), ""], ids=["local", "unset"])
def test_local_and_unset_modes_keep_the_checks_of_the_levels(tmp_path: Path, mode: str) -> None:
    config = load(tmp_path, _SUITE_MODE + _IMPACTED + _PHASE + mode)

    assert _phase_selection(config) == [("lint", "block"), ("suite", "block")]


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        pytest.param(
            _IMPACTED + _CI + _mode("ci"),
            r'verification.full_suite = "ci" needs \[merge_evidence\].*suite',
            id="no-evidence",
        ),
        pytest.param(
            _EVIDENCE + _CI + _mode("ci"),
            "needs a check named test-impacted",
            id="no-test-impacted",
        ),
        pytest.param(
            _IMPACTED + _EVIDENCE + _mode("ci"),
            "ci.checks does not list suite",
            id="suite-not-in-ci",
        ),
        pytest.param(
            _mode("local"),
            'verification.full_suite = "local": no phase-verify level lists suite',
            id="suite-not-verified",
        ),
        pytest.param(_mode("both"), 'must be "ci" or "local"', id="other-value"),
    ],
)
def test_an_unsafe_full_suite_mode_is_a_config_error(
    tmp_path: Path, extra: str, message: str
) -> None:
    with pytest.raises(ProjectConfigError, match=message):
        load(tmp_path, _SUITE_MODE + extra)

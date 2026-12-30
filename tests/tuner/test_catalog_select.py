from __future__ import annotations

from pathlib import Path

from orchestra.config.project_config import AREA_TRIGGERS, ProjectConfig, load_project_config
from orchestra.tuner.catalog import (
    FIRED_TRIGGERS,
    resolve_gate,
    select_checks,
    validate_catalog,
)

BASE = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]
"""


def _config(tmp_path: Path, body: str) -> ProjectConfig:
    (tmp_path / "orchestra.toml").write_text(BASE + body, encoding="utf-8")
    return load_project_config(tmp_path)


def _check(check_id: str, gate: str | None = None) -> str:
    gate_line = f'gate = "{gate}"\n' if gate else ""
    return f'[checks.{check_id}]\nkind = "static"\ncommand = "true"\n{gate_line}\n'


def _level(name: str, trigger: str, checks: list[str], gate: str | None = None) -> str:
    listed = ", ".join(f'"{c}"' for c in checks)
    gate_line = f'gate = "{gate}"\n' if gate else ""
    area_line = 'area = "levels"\n' if trigger in AREA_TRIGGERS else ""
    return (
        f'[levels.{name}]\ntrigger = "{trigger}"\nbudget = 60\nchecks = [{listed}]\n'
        f"{gate_line}{area_line}\n"
    )


def test_fired_triggers_are_edit_commit_task_close_phase_verify_and_land() -> None:
    assert {
        "edit",
        "commit",
        "task-close",
        "phase-verify",
        "land",
    } == FIRED_TRIGGERS
    assert "schedule" not in FIRED_TRIGGERS


def test_blocking_unreached_check_warns(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        _check("lint")
        + _check("orphan")
        + _level("task", "task-close", ["lint", "orphan"])
        + _level("phase", "phase-verify", ["lint"]),
    )
    warnings = validate_catalog(config)
    assert any("orphan" in w for w in warnings)
    assert not any("lint" in w for w in warnings)


def test_blocking_unreached_check_unlisted_in_any_level_warns(tmp_path: Path) -> None:
    config = _config(tmp_path, _check("loose") + _level("land", "land", []))
    assert any("loose" in w for w in validate_catalog(config))


def test_blocking_check_reached_by_land_or_phase_verify_does_not_warn(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        _check("a")
        + _check("b")
        + _level("phase", "phase-verify", ["a"])
        + _level("land", "land", ["b"]),
    )
    assert validate_catalog(config) == ()


def test_blocking_unreached_ignores_advisory_checks(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        _check("soft", gate="advise") + _level("task", "task-close", ["soft"]),
    )
    assert validate_catalog(config) == ()


def test_blocking_unreached_respects_level_advise_gate(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        _check("soft") + _level("task", "task-close", ["soft"], gate="advise"),
    )
    assert validate_catalog(config) == ()


def test_unfired_trigger_level_warns(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        _check("a") + _level("phase", "phase-verify", ["a"]) + _level("nightly", "schedule", ["a"]),
    )
    warnings = validate_catalog(config)
    assert any("nightly" in w and "schedule" in w for w in warnings)


def test_unfired_trigger_schedule_warns_and_fired_edit_and_commit_do_not(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        _check("a")
        + _level("hook", "commit", ["a"])
        + _level("typed", "edit", ["a"])
        + _level("watch", "schedule", ["a"]),
    )
    warnings = validate_catalog(config)
    assert any("watch" in w and "schedule" in w for w in warnings)
    assert not any("hook" in w or "typed" in w for w in warnings)


def test_unfired_trigger_not_reported_for_fired_levels(tmp_path: Path) -> None:
    config = _config(tmp_path, _check("a") + _level("land", "land", ["a"]))
    assert validate_catalog(config) == ()


def test_select_checks_returns_checks_for_trigger_in_level_order(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        _check("a")
        + _check("b")
        + _check("c")
        + _level("task", "task-close", ["b", "a"])
        + _level("land", "land", ["c"]),
    )
    selected = select_checks(config, "task-close")
    assert [s.check.id for s in selected] == ["b", "a"]
    assert [s.levels for s in selected] == [("task",), ("task",)]


def test_select_checks_empty_for_trigger_without_levels(tmp_path: Path) -> None:
    config = _config(tmp_path, _check("a") + _level("task", "task-close", ["a"]))
    assert select_checks(config, "land") == ()


def test_resolve_gate_check_over_level_over_block(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        _check("own", gate="block")
        + _check("inherit")
        + _check("plain")
        + _level("lv", "land", ["own", "inherit"], gate="advise")
        + _level("bare", "phase-verify", ["plain"]),
    )
    lv = config.levels["lv"]
    assert resolve_gate(config.checks["own"], lv) == "block"
    assert resolve_gate(config.checks["inherit"], lv) == "advise"
    assert resolve_gate(config.checks["plain"], config.levels["bare"]) == "block"


def test_dedupe_check_in_two_levels_on_one_trigger_block_wins(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        _check("shared")
        + _level("soft", "land", ["shared"], gate="advise")
        + _level("hard", "land", ["shared"], gate="block"),
    )
    selected = select_checks(config, "land")
    assert [s.check.id for s in selected] == ["shared"]
    assert selected[0].gate == "block"
    assert selected[0].levels == ("soft", "hard")


def test_dedupe_advise_only_stays_advise(tmp_path: Path) -> None:
    config = _config(
        tmp_path,
        _check("shared")
        + _level("one", "land", ["shared"], gate="advise")
        + _level("two", "land", ["shared"], gate="advise"),
    )
    selected = select_checks(config, "land")
    assert len(selected) == 1
    assert selected[0].gate == "advise"


def test_select_checks_blocks_unguarded_human_check_and_respects_advise_or_surface(
    tmp_path: Path,
) -> None:
    config = _config(
        tmp_path,
        """
[checks.signoff]
kind = "human"
command = "true"

[checks.soft_human]
kind = "human"
command = "true"
gate = "advise"

[checks.surfaced_human]
kind = "human"
command = "true"
disposition = "surface"

[checks.inherited_advise]
kind = "human"
command = "true"

[levels.phase]
trigger = "phase-verify"
budget = 60
checks = ["signoff", "soft_human", "surfaced_human"]

[levels.soft]
trigger = "land"
budget = 60
gate = "advise"
checks = ["inherited_advise"]
""",
    )

    phase_selected = {s.check.id: s.gate for s in select_checks(config, "phase-verify")}
    assert phase_selected == {
        "signoff": "block",
        "soft_human": "advise",
        "surfaced_human": "advise",
    }
    land_selected = {s.check.id: s.gate for s in select_checks(config, "land")}
    assert land_selected == {"inherited_advise": "advise"}

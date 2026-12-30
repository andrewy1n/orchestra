from __future__ import annotations

import ast
from dataclasses import replace

import pytest

from orchestra.canon.types import JsonObject
from orchestra.config.project_config import ProjectConfig
from orchestra.tuner.meta.runner import meta_runner, parse_source

UNIT = ("python", "-m", "pytest", "--confcutdir=tests/canon", "{tests}", "--junitxml={report}")
META = ["python", "-m", "pytest", "{tests}", "--junitxml={report}"]


def _config(meta: JsonObject | None = None) -> ProjectConfig:
    return ProjectConfig(
        runner=UNIT,
        land_adapter="none",
        land_configured=False,
        merge_policy="human",
        verify_config={} if meta is None else {"meta": meta},
        land_config={},
        replay_technique="unit",
        small_wave_budget_minutes=15,
    )


def test_meta_runner_falls_back_to_the_unit_runner_without_a_meta_table() -> None:
    assert meta_runner(_config()) == UNIT


def test_meta_runner_falls_back_when_the_meta_table_has_no_runner() -> None:
    assert meta_runner(_config({})) == UNIT


def test_meta_runner_prefers_the_meta_table_runner() -> None:
    table: JsonObject = {"runner": [*META]}
    assert meta_runner(_config(table)) == tuple(META)


def test_meta_runner_ignores_other_verify_tables() -> None:
    config = replace(_config(), verify_config={"meta-diff-coverage": {"runner": ["x"]}})
    assert meta_runner(config) == UNIT


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("pytest {tests} {report}", "non-empty argv list"),
        ([], "non-empty argv list"),
        (["pytest", 3, "{tests}", "{report}"], "only strings"),
        (["pytest", "{report}"], r"\{tests\} once"),
        (["pytest", "{tests}", "{tests}", "{report}"], r"\{tests\} once"),
        (["pytest", "{tests}"], r"\{report\}"),
    ],
)
def test_meta_runner_rejects_an_invalid_override(value: object, message: str) -> None:
    config = _config({"runner": value})  # pyright: ignore[reportArgumentType]  # invalid TOML values are the case under test.
    with pytest.raises(ValueError, match=message):
        meta_runner(config)


def test_parse_source_returns_a_module_for_valid_text_and_bytes() -> None:
    assert isinstance(parse_source("x = 1\n"), ast.Module)
    assert isinstance(parse_source(b"x = 1\n"), ast.Module)


def test_parse_source_returns_none_for_a_syntax_error() -> None:
    assert parse_source("def broken(:\n") is None

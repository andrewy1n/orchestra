from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.config.project_config import (
    TRIGGERS,
    ProjectConfig,
    ProjectConfigError,
    load_project_config,
)

AREA_TRIGGERS = ("post-merge", "schedule")
OTHER_TRIGGERS = tuple(trigger for trigger in TRIGGERS if trigger not in AREA_TRIGGERS)


def _load(root: Path, trigger: str, *lines: str) -> ProjectConfig:
    text = "\n".join(
        [
            "[verify.unit]",
            'runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]',
            "[checks.good]",
            'kind = "static"',
            'command = "true"',
            "[levels.watched]",
            f'trigger = "{trigger}"',
            "budget = 60",
            'checks = ["good"]',
            *lines,
            "",
        ]
    )
    (root / "orchestra.toml").write_text(text, encoding="utf-8")
    return load_project_config(root)


@pytest.mark.parametrize("trigger", AREA_TRIGGERS)
def test_a_level_after_merge_exposes_its_area(tmp_path: Path, trigger: str) -> None:
    config = _load(tmp_path, trigger, 'area = "delivery"')
    assert config.levels["watched"].area == "delivery"


@pytest.mark.parametrize("trigger", AREA_TRIGGERS)
def test_a_level_after_merge_requires_an_area(tmp_path: Path, trigger: str) -> None:
    with pytest.raises(ProjectConfigError, match=r"levels\.watched\.area"):
        _load(tmp_path, trigger)


@pytest.mark.parametrize("trigger", AREA_TRIGGERS)
@pytest.mark.parametrize("value", ['""', '"  "', "7", '["delivery"]'])
def test_a_level_after_merge_refuses_an_unusable_area(
    tmp_path: Path, trigger: str, value: str
) -> None:
    with pytest.raises(ProjectConfigError, match=r"levels\.watched\.area"):
        _load(tmp_path, trigger, f"area = {value}")


@pytest.mark.parametrize("trigger", OTHER_TRIGGERS)
def test_another_level_refuses_an_area(tmp_path: Path, trigger: str) -> None:
    with pytest.raises(ProjectConfigError, match=r"levels\.watched\.area"):
        _load(tmp_path, trigger, 'area = "delivery"')


@pytest.mark.parametrize("trigger", OTHER_TRIGGERS)
def test_another_level_has_no_area(tmp_path: Path, trigger: str) -> None:
    assert _load(tmp_path, trigger).levels["watched"].area is None

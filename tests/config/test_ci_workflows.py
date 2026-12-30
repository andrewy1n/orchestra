from pathlib import Path

import pytest

from orchestra.config.project_config import ProjectConfig, ProjectConfigError, load_project_config

BASE = """
[verify.unit]
runner = ["pytest", "{tests}", "{report}"]
"""


def load(tmp_path: Path, extra: str) -> ProjectConfig:
    (tmp_path / "orchestra.toml").write_text(BASE + extra, encoding="utf-8")
    return load_project_config(tmp_path)


def fails(tmp_path: Path, extra: str, message: str) -> None:
    with pytest.raises(ProjectConfigError, match=message):
        load(tmp_path, extra)


def test_workflows_table_maps_both_triggers_to_files(tmp_path: Path) -> None:
    config = load(
        tmp_path,
        """
[ci.workflows]
post-merge = ".github/workflows/merged.yml"
schedule = ".github/workflows/nightly.yml"
""",
    )
    assert dict(config.ci.workflows) == {
        "post-merge": ".github/workflows/merged.yml",
        "schedule": ".github/workflows/nightly.yml",
    }


@pytest.mark.parametrize("trigger", ["post-merge", "schedule"])
def test_workflows_table_accepts_one_trigger_alone(tmp_path: Path, trigger: str) -> None:
    config = load(tmp_path, f'[ci.workflows]\n{trigger} = "w.yml"\n')
    assert dict(config.ci.workflows) == {trigger: "w.yml"}


@pytest.mark.parametrize("extra", ["", '[ci]\nworkflow = "ci.yml"\n'])
def test_workflows_default_to_an_empty_table(tmp_path: Path, extra: str) -> None:
    assert dict(load(tmp_path, extra).ci.workflows) == {}


@pytest.mark.parametrize("key", ["land", "task-close", "postmerge", "nightly"])
def test_workflows_table_refuses_other_keys(tmp_path: Path, key: str) -> None:
    fails(tmp_path, f'[ci.workflows]\n{key} = "w.yml"\n', rf"ci\.workflows.*{key}")


@pytest.mark.parametrize("value", ['""', '"   "', "5", "true", '["w.yml"]'])
def test_workflows_table_refuses_a_value_that_is_not_a_file_name(
    tmp_path: Path, value: str
) -> None:
    fails(
        tmp_path,
        f"[ci.workflows]\nschedule = {value}\n",
        r"ci\.workflows\.schedule must be a non-empty string",
    )


def test_workflows_must_be_a_table(tmp_path: Path) -> None:
    fails(tmp_path, '[ci]\nworkflows = "w.yml"\n', r"ci\.workflows must be a TOML table")

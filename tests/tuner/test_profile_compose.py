from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.config.project_config import ProjectConfig, load_project_config
from orchestra.tuner.profiles.compose import compose, has_catalog
from orchestra.tuner.profiles.contract import (
    Detection,
    ProfileError,
    ProposedCheck,
    Setup,
    Skip,
)
from orchestra.tuner.profiles.discovery import Discovery, StackProfile

INSTALL = Setup("node", "web", "test -d node_modules || npm ci", "npm ci")


def _discovery(*detections: Detection, skipped: tuple[Skip, ...] = ()) -> Discovery:
    profiles = tuple(StackProfile(str(i), ("",), d) for i, d in enumerate(detections))
    return Discovery(profiles, skipped)


def _node() -> Detection:
    return Detection(
        checks=(
            ProposedCheck("node", "lint", "web", "static", "npm run lint", "commit", "web"),
            ProposedCheck("node", "build", "web", "static", "npm run build", "land", "web"),
        ),
        setups=(INSTALL,),
    )


def _go(directory: str = "") -> Detection:
    return Detection(
        checks=(
            ProposedCheck("go", "vet", directory, "static", "go vet ./...", "commit"),
            ProposedCheck("go", "test", directory, "dynamic", "go test ./...", "phase-verify"),
        )
    )


def _load(root: Path, text: str) -> ProjectConfig:
    (root / "orchestra.toml").write_text(text)
    return load_project_config(root)


def test_mixed_stacks_each_get_checks_in_their_directory(tmp_path: Path) -> None:
    config = _load(tmp_path, compose(_discovery(_node(), _go("svc/api")), None))

    assert {check.id: check.cwd for check in config.checks.values()} == {
        "node-lint-web": "web",
        "node-build-web": "web",
        "node-install-web": "web",
        "node-install-missing-web": "web",
        "go-vet-svc-api": "svc/api",
        "go-test-svc-api": "svc/api",
    }


def test_mixed_directories_with_the_same_slug_get_distinct_ids(tmp_path: Path) -> None:
    config = _load(tmp_path, compose(_discovery(_go("a/b"), _go("a-b")), None))

    assert len(config.checks) == 4
    assert sorted(check.cwd or "" for check in config.checks.values()) == [
        "a-b",
        "a-b",
        "a/b",
        "a/b",
    ]


def test_levels_cover_the_four_triggers_with_installs_first(tmp_path: Path) -> None:
    config = _load(tmp_path, compose(_discovery(_node(), _go()), None))

    assert {level.trigger: (level.budget, level.checks) for level in config.levels.values()} == {
        "commit": (120, ("node-install-missing-web", "node-lint-web", "go-vet")),
        "task-close": (900, ()),
        "phase-verify": (3600, ("node-install-missing-web", "go-test")),
        "land": (
            3600,
            ("node-install-web", "node-lint-web", "go-vet", "go-test", "node-build-web"),
        ),
    }


def test_levels_file_gets_a_placeholder_runner_and_no_land_adapter_side_effect(
    tmp_path: Path,
) -> None:
    config = _load(tmp_path, compose(_discovery(_go()), None))

    assert config.runner == ("false", "{tests}", "{report}")
    assert config.land_adapter == "none"
    assert config.land_configured


def test_levels_use_the_detected_unit_runner(tmp_path: Path) -> None:
    detection = Detection(checks=_go().checks, unit_runner=("python3", "{tests}", "{report}"))

    config = _load(tmp_path, compose(_discovery(detection), None))

    assert config.runner == ("python3", "{tests}", "{report}")


def test_levels_are_appended_after_the_existing_text(tmp_path: Path) -> None:
    existing = '[verify.unit]\nrunner = ["t", "{tests}", "{report}"]\n[land]\nadapter = "github-pr"'

    text = compose(_discovery(_go()), existing)

    assert text.startswith(existing)
    config = _load(tmp_path, text)
    assert config.runner == ("t", "{tests}", "{report}")
    assert config.land_adapter == "github-pr"


@pytest.mark.parametrize("existing", ["[checks]\n", "[levels]\n"])
def test_an_existing_catalog_is_refused(existing: str) -> None:
    assert has_catalog(existing)
    with pytest.raises(ProfileError, match="already declares"):
        compose(_discovery(_go()), existing)


def test_a_discovery_without_checks_is_refused_with_the_reasons() -> None:
    found = _discovery(Detection(), skipped=(Skip("web", "node: no lockfile"),))

    with pytest.raises(ProfileError, match="no lockfile"):
        compose(found, None)


@pytest.mark.parametrize("existing", ["not toml [", "verify = { replay = {} }\n"])
def test_a_result_that_cannot_load_is_refused(existing: str) -> None:
    with pytest.raises(ProfileError):
        compose(_discovery(_go()), existing)


def test_levels_reuse_one_install_check_when_it_needs_no_guard(tmp_path: Path) -> None:
    install = "poetry install --no-interaction"
    detection = Detection(
        checks=(ProposedCheck("python", "ruff", "", "static", "ruff check .", "commit", ""),),
        setups=(Setup("python", "", install, install),),
    )

    config = _load(tmp_path, compose(_discovery(detection), None))

    assert sorted(config.checks) == ["python-install", "python-ruff"]
    assert {name: level.checks for name, level in config.levels.items()} == {
        "commit": ("python-install", "python-ruff"),
        "task-close": (),
        "phase-verify": ("python-install",),
        "land": ("python-install", "python-ruff"),
    }

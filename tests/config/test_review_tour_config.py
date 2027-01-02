from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.config.project_config import (
    DEFAULT_TOUR_TIMEOUT_SECONDS,
    ProjectConfigError,
    load_project_config,
)

_RUNNER = 'runner = ["pytest", "{tests}", "--junitxml={report}"]'
_BASE = f"""\
[verify.unit]
{_RUNNER}

[checks.capture]
kind = "dynamic"
command = "true"

[review.visual]
check = "capture"
output_dir = ".suite/capture"
dashboard_url = "http://localhost:8765"
"""
_TOUR = """\

[review.tour]
command = "npm run tour"
guide = "dashboard/frontend/e2e/tour/guide.md"
"""


def test_review_tour_loads_with_defaults(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(_BASE + _TOUR, encoding="utf-8")
    config = load_project_config(tmp_path)
    assert config.review.tour is not None
    assert config.review.tour.command == "npm run tour"
    assert config.review.tour.guide == "dashboard/frontend/e2e/tour/guide.md"
    assert config.review.tour.cwd is None
    assert config.review.tour.timeout == DEFAULT_TOUR_TIMEOUT_SECONDS == 900


def test_review_tour_reads_cwd_and_timeout(tmp_path: Path) -> None:
    text = _BASE + _TOUR.replace(
        'guide = "dashboard/frontend/e2e/tour/guide.md"',
        'guide = "dashboard/frontend/e2e/tour/guide.md"\ncwd = "dashboard/frontend"\ntimeout = 120',
    )
    (tmp_path / "orchestra.toml").write_text(text, encoding="utf-8")
    config = load_project_config(tmp_path)
    assert config.review.tour is not None
    assert config.review.tour.cwd == "dashboard/frontend"
    assert config.review.tour.timeout == 120


def test_review_tour_is_absent_by_default(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(_BASE, encoding="utf-8")
    assert load_project_config(tmp_path).review.tour is None


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('command = "npm run tour"', 'command = "npm run tour"\nextra = "x"', "extra"),
        ('command = "npm run tour"', "", "command"),
        ('guide = "dashboard/frontend/e2e/tour/guide.md"', "", "guide"),
        (
            'guide = "dashboard/frontend/e2e/tour/guide.md"',
            'guide = "../guide.md"',
            "guide",
        ),
        (
            'guide = "dashboard/frontend/e2e/tour/guide.md"',
            'guide = "/tmp/guide.md"',
            "guide",
        ),
        (
            'guide = "dashboard/frontend/e2e/tour/guide.md"',
            'guide = "dashboard/frontend/e2e/tour/guide.md"\ncwd = "../outside"',
            "cwd",
        ),
        (
            'guide = "dashboard/frontend/e2e/tour/guide.md"',
            'guide = "dashboard/frontend/e2e/tour/guide.md"\ntimeout = 0',
            "timeout",
        ),
        (
            'guide = "dashboard/frontend/e2e/tour/guide.md"',
            'guide = "dashboard/frontend/e2e/tour/guide.md"\ntimeout = "900"',
            "timeout",
        ),
    ],
)
def test_invalid_review_tour_config_names_the_key(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    (tmp_path / "orchestra.toml").write_text((_BASE + _TOUR).replace(old, new), encoding="utf-8")
    with pytest.raises(ProjectConfigError, match=message):
        load_project_config(tmp_path)


def test_review_tour_without_visual_names_the_key(tmp_path: Path) -> None:
    text = f"""[verify.unit]
{_RUNNER}

{_TOUR.strip()}
"""
    (tmp_path / "orchestra.toml").write_text(text, encoding="utf-8")
    with pytest.raises(ProjectConfigError, match="visual"):
        load_project_config(tmp_path)

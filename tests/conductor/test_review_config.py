from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from orchestra.config.project_config import (
    ProjectConfigError,
    ReviewExternalSettings,
    ReviewSettings,
    load_project_config,
    load_project_config_at_revision,
)

BASE = '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n'


def _load(tmp_path: Path, section: str) -> ReviewSettings:
    (tmp_path / "orchestra.toml").write_text(BASE + section, encoding="utf-8")
    return load_project_config(tmp_path).review


def test_a_config_without_a_review_section_has_no_reviewers(tmp_path: Path) -> None:
    assert _load(tmp_path, "") == ReviewSettings()


@pytest.mark.parametrize(
    "section", ["[review]\n", "[review.external]\n", "[review.external]\nreviewers = []\n"]
)
def test_a_review_table_without_logins_has_no_reviewers(tmp_path: Path, section: str) -> None:
    assert _load(tmp_path, section).external.reviewers == ()


def test_review_external_reviewers_loads_logins_in_order(tmp_path: Path) -> None:
    section = '[review.external]\nreviewers = ["AndrewY1n", "octocat"]\n'
    assert _load(tmp_path, section) == ReviewSettings(
        external=ReviewExternalSettings(reviewers=("AndrewY1n", "octocat"))
    )


def test_owned_rules_and_repository_rules_can_coexist(tmp_path: Path) -> None:
    section = '[review]\nowned_rules = "owners.toml"\nrules = "rules.toml"\n'
    assert _load(tmp_path, section) == ReviewSettings(owned_rules="owners.toml", rules="rules.toml")


@pytest.mark.parametrize(
    ("section", "message"),
    [
        ("[review]\nowner = 1\n", "review has an unknown key: owner"),
        ("[review.other]\nreviewers = []\n", "review has an unknown key: other"),
        ("[review.external]\nowner = 1\n", "review.external has an unknown key: owner"),
        (
            '[review.external]\nreviewer = ["andrewy1n"]\n',
            "review.external has an unknown key: reviewer",
        ),
        ("[review]\nexternal = 1\n", "review.external must be a TOML table"),
        ("[review]\nrules = 1\n", r"review\.rules must be a non-empty string"),
    ],
)
def test_an_unknown_review_key_is_rejected(tmp_path: Path, section: str, message: str) -> None:
    with pytest.raises(ProjectConfigError, match=message):
        _load(tmp_path, section)


def test_review_must_be_a_table(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text('review = "andrewy1n"\n' + BASE, encoding="utf-8")

    with pytest.raises(ProjectConfigError, match="review must be a TOML table"):
        load_project_config(tmp_path)


@pytest.mark.parametrize(
    "line",
    [
        'reviewers = "andrewy1n"',
        "reviewers = 1",
        "reviewers = true",
        "reviewers = [1]",
        'reviewers = [""]',
        'reviewers = [" "]',
        'reviewers = ["andrew y1n"]',
        'reviewers = ["andrewy1n", ""]',
    ],
)
def test_a_value_that_is_not_a_list_of_logins_is_rejected(tmp_path: Path, line: str) -> None:
    with pytest.raises(
        ProjectConfigError,
        match=r"review\.external\.reviewers must be a list of non-empty logins",
    ):
        _load(tmp_path, f"[review.external]\n{line}\n")


def test_this_repository_sets_the_external_reviewer() -> None:
    root = Path(__file__).resolve().parents[2]
    assert load_project_config(root).review.external.reviewers == ("andrewy1n",)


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


def test_a_reviewer_added_only_on_the_phase_branch_is_ignored(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _init_repo(root)
    (root / "orchestra.toml").write_text(
        BASE + '[review.external]\nreviewers = ["andrewy1n"]\n',
        encoding="utf-8",
    )
    _commit(root, "landing base")
    _git(root, "checkout", "-q", "-b", "phase")
    (root / "orchestra.toml").write_text(
        BASE + '[review.external]\nreviewers = ["andrewy1n", "phase-only"]\n',
        encoding="utf-8",
    )
    _commit(root, "add a phase-only reviewer")

    assert load_project_config_at_revision(root, "main").review.external.reviewers == ("andrewy1n",)
    assert load_project_config(root).review.external.reviewers == ("andrewy1n", "phase-only")

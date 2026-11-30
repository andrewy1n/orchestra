from pathlib import Path

import pytest
import yaml

from orchestra.conductor.landing.ci_checks import CheckList, CheckListError, load_checks
from tests.ci_agreement import CI_ONLY_STEPS, problems

ROOT = Path(__file__).resolve().parents[2]
CHECK_LIST = ROOT / "ci-checks.toml"
CI = ROOT / ".github" / "workflows" / "ci.yml"

GOOD = """
python = "3.10"

[[check]]
name = "ruff-check"
command = "uvx ruff@0.13.1 check ."

[[check]]
name = "types"
command = "uv run basedpyright"
"""

NO_PYTHON = """
[[check]]
name = "types"
command = "uv run basedpyright"
"""

EMPTY_LIST = """
python = "3.10"
"""

DUPLICATE_NAME = """
python = "3.10"

[[check]]
name = "types"
command = "uv run basedpyright"

[[check]]
name = "types"
command = "uvx ruff@0.13.1 check ."
"""

EMPTY_COMMAND = """
python = "3.10"

[[check]]
name = "types"
command = "  "
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "ci-checks.toml"
    path.write_text(text)
    return path


def ci_run_texts() -> set[str]:
    data = yaml.safe_load(CI.read_text())
    texts: set[str] = set()
    for job in data["jobs"].values():
        for step in job.get("steps", []):
            run = step.get("run")
            if run is None:
                continue
            texts.add(run.strip())
            texts.update(line.strip() for line in run.splitlines() if line.strip())
    return texts


def test_check_list_loads_and_rejects_bad_files_good_file(tmp_path: Path) -> None:
    loaded = load_checks(write(tmp_path, GOOD))
    assert isinstance(loaded, CheckList)
    assert loaded.python == "3.10"
    assert [(c.name, c.command) for c in loaded.checks] == [
        ("ruff-check", "uvx ruff@0.13.1 check ."),
        ("types", "uv run basedpyright"),
    ]


def test_check_list_loads_and_rejects_bad_files_missing_file(tmp_path: Path) -> None:
    with pytest.raises(CheckListError):
        load_checks(tmp_path / "absent.toml")


@pytest.mark.parametrize(
    "text",
    [NO_PYTHON, EMPTY_LIST, DUPLICATE_NAME, EMPTY_COMMAND],
    ids=["missing-python", "empty-list", "duplicate-name", "empty-command"],
)
def test_check_list_loads_and_rejects_bad_files_bad_content(tmp_path: Path, text: str) -> None:
    with pytest.raises(CheckListError):
        load_checks(write(tmp_path, text))


def test_ci_runs_every_check_list_command() -> None:
    loaded = load_checks(CHECK_LIST)
    runs = ci_run_texts()
    missing = [c.command for c in loaded.checks if c.command.strip() not in runs]
    assert not missing, f"commands absent from ci.yml run steps: {missing}"


def test_ci_runs_every_check_list_command_covers_semgrep_extras() -> None:
    commands = [c.command for c in load_checks(CHECK_LIST).checks]
    assert any("semgrep" in c and ".semgrep/assertions" in c for c in commands)
    assert any("scripts/check_semgrep_baseline.py" in c for c in commands)


SEEDED_LIST = """
python = "3.10"

[[check]]
name = "types"
command = "uv run basedpyright"
"""

SEEDED_WORKFLOW = """
jobs:
  types:
    steps:
      - uses: astral-sh/setup-uv@v1
        with:
          python-version: "3.10"
      - run: uv run basedpyright
"""

SEEDED_WITH_EXTRA_RUN = SEEDED_WORKFLOW + "      - run: make deploy\n"

SEEDED_WITH_OLD_PYTHON = SEEDED_WORKFLOW.replace('"3.10"', '"3.9"')


def seeded_list(tmp_path: Path) -> CheckList:
    return load_checks(write(tmp_path, SEEDED_LIST))


def test_ci_check_missing_from_list_fails_for_unlisted_run_line(tmp_path: Path) -> None:
    found = problems(SEEDED_WITH_EXTRA_RUN, seeded_list(tmp_path), {})
    assert any("make deploy" in item for item in found)


def test_ci_check_missing_from_list_fails_passes_when_line_is_exempt(tmp_path: Path) -> None:
    exempt = {"make deploy": "deploy step outside the check list"}
    assert problems(SEEDED_WITH_EXTRA_RUN, seeded_list(tmp_path), exempt) == []


def test_ci_check_missing_from_list_fails_passes_when_workflow_matches_list(tmp_path: Path) -> None:
    assert problems(SEEDED_WORKFLOW, seeded_list(tmp_path), {}) == []


def test_ci_check_missing_from_list_fails_for_stale_ci_only_entry(tmp_path: Path) -> None:
    stale = {"make gone": "step removed from the workflow"}
    found = problems(SEEDED_WORKFLOW, seeded_list(tmp_path), stale)
    assert any("make gone" in item for item in found)


def test_ci_check_missing_from_list_fails_for_python_version_mismatch(tmp_path: Path) -> None:
    found = problems(SEEDED_WITH_OLD_PYTHON, seeded_list(tmp_path), {})
    assert any("3.9" in item for item in found)


def test_ci_check_missing_from_list_fails_real_ci_agrees_with_check_list() -> None:
    assert problems(CI.read_text(), load_checks(CHECK_LIST), CI_ONLY_STEPS) == []


def check_names() -> list[str]:
    return [c.name for c in load_checks(CHECK_LIST).checks]


def test_frontend_install_precedes_frontend_checks() -> None:
    checks = load_checks(CHECK_LIST).checks
    installs = [
        i for i, c in enumerate(checks) if c.command == "npm ci" and c.cwd == "dashboard/frontend"
    ]
    assert installs, "no `npm ci` check in dashboard/frontend"
    frontend = [i for i, c in enumerate(checks) if c.name.startswith("frontend-")]
    assert frontend
    late = [checks[i].name for i in frontend if i < installs[0] and i != installs[0]]
    assert not late, f"frontend checks before the install: {late}"


def test_test_orchestra_runs_after_frontend_build() -> None:
    names = check_names()
    assert "frontend-install" in names, "frontend-install check is missing"
    assert names.index("frontend-install") < names.index("frontend-build")
    assert names.index("frontend-build") < names.index("test-orchestra")


def test_python_checks_run_through_uv() -> None:
    bare = [
        c.command
        for c in load_checks(CHECK_LIST).checks
        if c.command.startswith(("python3 ", "python "))
    ]
    assert not bare, f"commands bypass uv: {bare}"

import json
from collections.abc import Mapping
from pathlib import Path

import pytest

from orchestra.cli import main
from orchestra.conductor.landing import ci_parity

LAND_FILE = ".github/workflows/ci.yml"
MERGED_FILE = ".github/workflows/merged.yml"
NIGHTLY_FILE = ".github/workflows/nightly.yml"

BASE = """
[verify.unit]
runner = ["pytest", "{tests}", "--junitxml={report}"]

[checks.types]
kind = "static"
command = "uv run basedpyright"

[checks.scan]
kind = "static"
command = "uv run scan"

[levels.land]
trigger = "land"
budget = 600
checks = ["types"]
"""

MERGED_LEVEL = (
    '[levels.merged]\ntrigger = "post-merge"\narea = "ci"\nbudget = 600\nchecks = ["scan"]\n'
)
NIGHTLY_LEVEL = (
    '[levels.nightly]\ntrigger = "schedule"\narea = "ci"\nbudget = 600\nchecks = ["scan"]\n'
)

CI = f'[ci]\nworkflow = "{LAND_FILE}"\npython = "3.10"\n'

RUN_MERGED = "uv run orchestra levels run --level merged"
RUN_NIGHTLY = "uv run orchestra levels run --level nightly"
LAND_RUN = "uv run basedpyright"


def workflow(*runs: str) -> str:
    steps = [{"run": run} for run in runs]
    return json.dumps({"jobs": {"checks": {"steps": steps}}})


def mapping(**triggers: str) -> str:
    lines = [f'{key.replace("_", "-")} = "{path}"' for key, path in triggers.items()]
    return "\n".join(["[ci.workflows]", *lines, ""])


def ci_only(run: str) -> str:
    return f'[[ci.only]]\nrun = {json.dumps(run)}\nreason = "needed in CI"\n'


def seed(root: Path, *sections: str, files: Mapping[str, str] | None = None) -> Path:
    written = {LAND_FILE: workflow(LAND_RUN), **(files or {})}
    for name, text in written.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (root / "orchestra.toml").write_text(BASE + CI + "\n".join(sections), encoding="utf-8")
    return root


def seed_merged(root: Path, *runs: str, extra: str = "") -> Path:
    return seed(
        root,
        mapping(post_merge=MERGED_FILE),
        MERGED_LEVEL,
        extra,
        files={MERGED_FILE: workflow(*runs)},
    )


def only_problem(root: Path, *fragments: str) -> None:
    found = ci_parity.problems(root)
    assert len(found) == 1, found
    for fragment in fragments:
        assert fragment in found[0], found


def test_repo_without_trigger_levels_or_mapping_is_unchanged(tmp_path: Path) -> None:
    assert ci_parity.problems(seed(tmp_path)) == []


@pytest.mark.parametrize(
    ("level", "name", "trigger"),
    [(MERGED_LEVEL, "merged", "post-merge"), (NIGHTLY_LEVEL, "nightly", "schedule")],
)
def test_level_without_a_workflow_for_its_trigger_is_a_problem(
    tmp_path: Path, level: str, name: str, trigger: str
) -> None:
    only_problem(seed(tmp_path, level), name, trigger, "workflow")


def test_mapping_for_the_other_trigger_does_not_cover_a_level(tmp_path: Path) -> None:
    root = seed(
        tmp_path,
        mapping(post_merge=MERGED_FILE),
        MERGED_LEVEL,
        NIGHTLY_LEVEL,
        files={MERGED_FILE: workflow(RUN_MERGED)},
    )
    only_problem(root, "nightly", "schedule")


@pytest.mark.parametrize("flags", ["", " --cwd .", ' --base "$BASE" --cwd .'])
def test_level_run_line_with_or_without_flags_covers_the_level(tmp_path: Path, flags: str) -> None:
    root = seed(
        tmp_path,
        mapping(post_merge=MERGED_FILE, schedule=NIGHTLY_FILE),
        MERGED_LEVEL,
        NIGHTLY_LEVEL,
        files={
            MERGED_FILE: workflow(RUN_MERGED + flags),
            NIGHTLY_FILE: workflow(RUN_NIGHTLY + flags),
        },
    )
    assert ci_parity.problems(root) == []


def test_workflow_without_the_level_run_line_is_a_problem(tmp_path: Path) -> None:
    only_problem(seed_merged(tmp_path), "merged", MERGED_FILE)


@pytest.mark.parametrize(
    "line",
    [
        RUN_MERGED + "-extra",
        RUN_MERGED + " && echo done",
        RUN_MERGED + "\necho done",
        "echo " + RUN_MERGED,
        RUN_MERGED + " --cwd . && echo done",
        RUN_MERGED + " --cwd .; echo done",
        RUN_MERGED + " --cwd . | tee log",
    ],
)
def test_run_line_that_is_not_exactly_the_level_run_does_not_cover_it(
    tmp_path: Path, line: str
) -> None:
    found = ci_parity.problems(seed_merged(tmp_path, line))
    assert any("merged" in problem and "no run line" in problem for problem in found), found


def test_level_run_line_in_the_wrong_trigger_workflow_does_not_cover(tmp_path: Path) -> None:
    root = seed(
        tmp_path,
        mapping(post_merge=MERGED_FILE, schedule=NIGHTLY_FILE),
        MERGED_LEVEL,
        NIGHTLY_LEVEL,
        files={
            MERGED_FILE: workflow(RUN_MERGED, RUN_NIGHTLY),
            NIGHTLY_FILE: workflow("uv sync"),
        },
    )
    found = ci_parity.problems(root)
    assert any(MERGED_FILE in line and RUN_NIGHTLY in line for line in found), found
    assert any(NIGHTLY_FILE in line and "no run line" in line for line in found), found


def test_each_level_of_one_trigger_needs_its_own_run_line(tmp_path: Path) -> None:
    second = '[levels.audit]\ntrigger = "post-merge"\narea = "ci"\nbudget = 5\nchecks = ["scan"]\n'
    only_problem(seed_merged(tmp_path, RUN_MERGED, extra=second), "audit")


@pytest.mark.parametrize("make_directory", [False, True], ids=["missing", "unreadable"])
def test_missing_or_unreadable_workflow_file_is_a_problem(
    tmp_path: Path, make_directory: bool
) -> None:
    root = seed(tmp_path, mapping(post_merge=MERGED_FILE), MERGED_LEVEL)
    if make_directory:
        (root / MERGED_FILE).mkdir()
    only_problem(root, MERGED_FILE, "cannot read")


@pytest.mark.parametrize("text", ["jobs: [unclosed\n", "- a\n"])
def test_workflow_file_that_cannot_be_parsed_fails_parity(tmp_path: Path, text: str) -> None:
    root = seed(tmp_path, mapping(post_merge=MERGED_FILE), MERGED_LEVEL, files={MERGED_FILE: text})
    with pytest.raises(ValueError, match=f"cannot parse workflow {MERGED_FILE}"):
        ci_parity.problems(root)


def test_mapped_workflow_is_checked_when_no_level_uses_its_trigger(tmp_path: Path) -> None:
    only_problem(seed(tmp_path, mapping(schedule=NIGHTLY_FILE)), NIGHTLY_FILE, "cannot read")


def test_run_line_for_an_unknown_level_is_a_problem(tmp_path: Path) -> None:
    line = "uv run orchestra levels run --level ghost"
    only_problem(seed_merged(tmp_path, RUN_MERGED, line), "unknown level", "ghost", MERGED_FILE)


def test_ci_only_does_not_excuse_an_unknown_level(tmp_path: Path) -> None:
    line = "uv run orchestra levels run --level ghost"
    root = seed_merged(tmp_path, RUN_MERGED, line, extra=ci_only(line))
    only_problem(root, "unknown level", "ghost")


@pytest.mark.parametrize(
    "line", ["echo surprise", LAND_RUN, "uv run orchestra levels run --level land"]
)
def test_uncovered_run_line_in_a_trigger_workflow_is_a_problem(tmp_path: Path, line: str) -> None:
    only_problem(seed_merged(tmp_path, RUN_MERGED, line), line, MERGED_FILE, "ci.only")


def test_ci_only_entry_allows_an_uncovered_run_line_in_a_trigger_workflow(tmp_path: Path) -> None:
    root = seed_merged(tmp_path, "uv sync", RUN_MERGED, extra=ci_only("uv sync"))
    assert ci_parity.problems(root) == []


def test_ci_only_entry_no_configured_workflow_runs_is_stale_once(tmp_path: Path) -> None:
    root = seed_merged(tmp_path, RUN_MERGED, extra=ci_only("npm run gone"))
    only_problem(root, "stale ci.only", "npm run gone")


def test_ci_only_entry_run_by_the_land_workflow_is_not_stale(tmp_path: Path) -> None:
    root = seed(
        tmp_path,
        mapping(post_merge=MERGED_FILE),
        MERGED_LEVEL,
        ci_only("npm run e2e"),
        files={
            LAND_FILE: workflow(LAND_RUN, "npm run e2e"),
            MERGED_FILE: workflow(RUN_MERGED),
        },
    )
    assert ci_parity.problems(root) == []


def test_one_file_may_serve_both_triggers(tmp_path: Path) -> None:
    root = seed(
        tmp_path,
        mapping(post_merge=MERGED_FILE, schedule=MERGED_FILE),
        MERGED_LEVEL,
        NIGHTLY_LEVEL,
        files={MERGED_FILE: workflow(RUN_MERGED, RUN_NIGHTLY)},
    )
    assert ci_parity.problems(root) == []


def test_land_workflow_may_also_serve_a_trigger(tmp_path: Path) -> None:
    root = seed(
        tmp_path,
        mapping(post_merge=LAND_FILE),
        MERGED_LEVEL,
        files={LAND_FILE: workflow(LAND_RUN, RUN_MERGED)},
    )
    assert ci_parity.problems(root) == []


def test_level_run_line_in_an_unmapped_land_workflow_stays_a_problem(tmp_path: Path) -> None:
    root = seed(
        tmp_path,
        mapping(post_merge=MERGED_FILE),
        MERGED_LEVEL,
        files={LAND_FILE: workflow(LAND_RUN, RUN_MERGED), MERGED_FILE: workflow(RUN_MERGED)},
    )
    only_problem(root, "no check or ci.only entry names", RUN_MERGED)


def test_land_level_run_in_a_trigger_workflow_does_not_satisfy_land_parity(
    tmp_path: Path,
) -> None:
    root = seed(
        tmp_path,
        mapping(post_merge=MERGED_FILE),
        MERGED_LEVEL,
        ci_only("uv sync"),
        files={
            LAND_FILE: workflow("uv sync"),
            MERGED_FILE: workflow(RUN_MERGED, LAND_RUN),
        },
    )
    found = ci_parity.problems(root)
    assert any("land check command has no CI run line" in line for line in found), found


def test_parity_command_reports_a_trigger_workflow_problem(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = seed(tmp_path, mapping(post_merge=MERGED_FILE), MERGED_LEVEL)
    assert main(["levels", "parity", "--cwd", str(root)]) == 1
    document = json.loads(capsys.readouterr().out)
    assert document["ok"] is False
    assert any(MERGED_FILE in line for line in document["problems"])


def test_run_line_with_an_open_quote_fails_parity(tmp_path: Path) -> None:
    root = seed_merged(tmp_path, RUN_MERGED + ' --base "open')
    with pytest.raises(ValueError, match="cannot parse run line"):
        ci_parity.problems(root)

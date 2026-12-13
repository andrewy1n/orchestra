import ast
import re
from functools import cache
from pathlib import Path

from tests.guard_scan import GuardScanError, scan_python

REPO = Path(__file__).resolve().parents[2]
TESTS = REPO / "tests"

ROOTS = {
    "orchestra.score": "score",
    "orchestra.conductor": "conductor",
    "orchestra.composer": "composer",
    "orchestra.stage": "stage",
    "orchestra.canon": "canon",
    "orchestra.metrics": "metrics",
    "orchestra.sessions": "sessions",
    "orchestra.tools": "tools",
    "orchestra.tuner": "tuner",
    "orchestra.views": "views",
    "dashboard": "dashboard",
    "evals": "evals",
    "installer": "installer",
}


PLACED = frozenset(
    {"score", "conductor", "composer", "stage", "installer", "dashboard", "tuner", "tools"}
)

NOT_PLACED: dict[str, str] = {
    "canon": (
        "test_artifact_store, test_store_module, test_store_resolution, test_workflow_records,"
        " test_retired_types, test_goal_close, test_phase_position, test_record_reader,"
        " test_session_report, test_views_derived and test_idea_conversion need tests/conftest.py"
        " fixtures and env (store, copy_store, make_git_repo, REPO_ROOT, CANON_SCHEMA_PATH)"
        " that CI's --confcutdir=tests/canon run does not load"
    ),
    "metrics": "no tests/metrics folder exists; metrics tests stay in tests/",
    "sessions": "no tests/sessions folder exists; sessions tests stay in tests/",
    "views": "no tests/views folder exists; views tests stay in tests/",
    "evals": "no tests/evals folder exists; evals tests stay in tests/",
}


def uncovered_component_folders(roots: dict[str, str], repo: Path) -> list[str]:
    folders = {
        path.parent.relative_to(repo).as_posix()
        for path in (*repo.glob("orchestra/*/__init__.py"), *repo.glob("*/__init__.py"))
        if path.parent.name not in {"orchestra", "tests"}
    }
    covered = {root.replace(".", "/") for root in roots}
    return sorted(folders - covered)


def _root_of(name: str) -> str | None:
    for root in ROOTS:
        if name == root or name.startswith(root + "."):
            return ROOTS[root]
    return None


@cache
def _trees(directory: Path) -> dict[Path, ast.Module]:
    return dict(scan_python(directory, (".",)))


def _tree(path: Path) -> ast.Module:
    try:
        return _trees(path.parent)[Path(path.name)]
    except KeyError as error:
        raise GuardScanError(f"{path}: not scanned") from error


def _imported_roots(path: Path, accepted: frozenset[str] = PLACED) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
            if node.module == "orchestra":
                names += [f"orchestra.{alias.name}" for alias in node.names]
        else:
            continue
        for name in names:
            root = _root_of(name)
            if root in accepted:
                found.add(root)
    return found


def _modules() -> list[Path]:
    return sorted(TESTS.rglob("test_*.py"))


def _rel(path: Path) -> str:
    return path.relative_to(REPO).as_posix()


CROSS_COMPONENT = {"test_architecture_view.py", "test_architecture_two_areas.py"}


def stale_cross_component(exempt: set[str], tests_dir: Path) -> list[str]:
    return sorted(
        name
        for name in exempt
        if (tests_dir / name).is_file() and len(_imported_roots(tests_dir / name)) < 2
    )


def test_cross_component_exemptions_import_two_roots():
    assert stale_cross_component(CROSS_COMPONENT, TESTS) == []


def test_cross_component_exemptions_exist():
    missing = sorted(name for name in CROSS_COMPONENT if not (TESTS / name).is_file())
    assert not missing, f"exempted modules are missing from tests/: {missing}"


def _assert_in_place(root: str) -> None:
    misplaced = [
        _rel(path) for path in sorted(TESTS.glob("test_*.py")) if _imported_roots(path) == {root}
    ]
    assert not misplaced, f"modules importing only {root} belong under tests/{root}/: {misplaced}"


def test_score_modules_in_place():
    _assert_in_place("score")


def test_conductor_modules_in_place():
    _assert_in_place("conductor")


def test_composer_modules_in_place():
    _assert_in_place("composer")


def test_installer_modules_in_place():
    _assert_in_place("installer")


def test_tuner_modules_in_place():
    assert "tuner" in PLACED
    _assert_in_place("tuner")


def test_tools_modules_in_place():
    assert "tools" in PLACED
    _assert_in_place("tools")


def test_dashboard_modules_in_place():
    assert "dashboard" in PLACED
    _assert_in_place("dashboard")


def test_root_definition_is_shared():
    import inspect

    default_accepted = set(inspect.signature(_imported_roots).parameters["accepted"].default)
    assert default_accepted == set(PLACED)
    assert {"dashboard", "tuner", "tools"} <= set(PLACED)
    assert "canon" not in PLACED


UNPLACEABLE_CANON = (
    "test_artifact_store",
    "test_store_module",
    "test_store_resolution",
    "test_workflow_records",
    "test_retired_types",
    "test_goal_close",
    "test_phase_position",
    "test_record_reader",
    "test_session_report",
    "test_views_derived",
    "test_idea_conversion",
)


def test_canon_not_placed_reason_names_unplaceable_modules():
    reason = NOT_PLACED["canon"]
    outside_canon = {path.stem for path in _modules() if not path.is_relative_to(TESTS / "canon")}
    missing = [name for name in UNPLACEABLE_CANON if name not in outside_canon]
    unnamed = [name for name in UNPLACEABLE_CANON if name not in reason]
    assert not missing, f"listed canon modules are missing from the main test suite: {missing}"
    assert not unnamed, f"NOT_PLACED['canon'] does not name: {unnamed}"


def test_multi_root_modules_stay():
    moved = [
        _rel(path)
        for path in _modules()
        if path.parent != TESTS
        and path.relative_to(TESTS).parts[0] in PLACED
        and path.relative_to(TESTS).parts[0] not in (found := _imported_roots(path))
        and len(found) >= 2
    ]
    assert not moved, f"modules importing two or more roots must stay in tests/: {moved}"


def test_no_stage_directory():
    assert not (TESTS / "stage").exists()


PINS = TESTS / "component_layout_pins.txt"


def _pinned_under(directory: str) -> list[str]:
    prefix = directory.rstrip("/") + "/"
    lines = PINS.read_text(encoding="utf-8").splitlines()
    return [line for line in lines if line.startswith(prefix)]


def _assert_stays(relpath: str) -> None:
    target = REPO / relpath
    assert target.exists(), f"{relpath} is missing"
    if target.is_dir():
        pinned = _pinned_under(relpath)
        assert pinned, f"no pinned modules under {relpath}"
        missing = [path for path in pinned if not (REPO / path).exists()]
        assert not missing, f"pinned modules moved or deleted from {relpath}: {missing}"


def test_cli_packaging_stays():
    _assert_stays("tests/packaging/test_cli_packaging.py")


def test_wheel_contents_stays():
    _assert_stays("tests/packaging/test_wheel_contents.py")


def test_canon_tests_stay():
    _assert_stays("tests/canon")


def test_tuner_tests_stay():
    _assert_stays("tests/tuner")


def test_dashboard_tests_stay():
    _assert_stays("tests/dashboard")


def test_integration_tests_stay():
    _assert_stays("tests/integration")


def test_tools_tests_stay():
    _assert_stays("tests/tools")


def _normalize(command: str) -> str:
    command = command.strip()
    command = re.sub(r"^run:\s*", "", command)
    command = command.replace("-p no:cacheprovider", "")
    return " ".join(command.split())


def _pytest_commands(text: str) -> list[str]:
    return [_normalize(line) for line in text.splitlines() if "uv run pytest" in line]


def _readme_testing_commands() -> list[str]:
    text = (REPO / "README.md").read_text(encoding="utf-8")
    block = text.split("Run the full suite as three pytest processes:", 1)[1]
    block = block.split("```", 2)[1]
    return _pytest_commands(block)


def test_ci_runs_readme_commands():
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    ci_commands = [c.removeprefix("- ").strip() for c in _pytest_commands(ci)]
    ci_commands = [_normalize(c.removeprefix("run:").strip()) for c in ci_commands]
    readme = _readme_testing_commands()
    assert len(readme) == 3
    assert ci_commands == readme
    ignores = {
        token
        for command in ci_commands
        for token in command.split()
        if token.startswith("--ignore")
    }
    assert ignores == {"--ignore=tests/canon", "--ignore=tests/tuner"}


def test_bypass_roots_missing_a_component_folder_on_disk_is_reported(tmp_path: Path):
    from tests.guards.test_component_layout import uncovered_component_folders

    for folder in ("orchestra/score", "orchestra/conductor", "installer"):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "__init__.py").write_text("")
    roots = {"orchestra.score": "score", "installer": "installer"}
    assert uncovered_component_folders(roots, tmp_path) == ["orchestra/conductor"]


def test_bypass_roots_covering_every_component_folder_report_nothing(tmp_path: Path):
    from tests.guards.test_component_layout import uncovered_component_folders

    for folder in ("orchestra/score", "installer"):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "__init__.py").write_text("")
    roots = {"orchestra.score": "score", "installer": "installer"}
    assert uncovered_component_folders(roots, tmp_path) == []


def test_bypass_roots_cover_every_component_folder_in_the_repository():
    from tests.guards.test_component_layout import uncovered_component_folders

    assert uncovered_component_folders(ROOTS, REPO) == []


def test_bypass_cross_component_exemption_importing_one_root_is_stale(tmp_path: Path):
    from tests.guards.test_component_layout import stale_cross_component

    (tmp_path / "test_single.py").write_text("import orchestra.score\n")
    (tmp_path / "test_multi.py").write_text("import orchestra.score\nimport installer\n")
    assert stale_cross_component({"test_single.py", "test_multi.py"}, tmp_path) == [
        "test_single.py"
    ]


def test_not_placed_reasons_are_non_empty():
    from tests.guards.test_component_layout import NOT_PLACED

    assert all(reason.strip() for reason in NOT_PLACED.values())


def test_every_root_is_placed_or_not_placed():
    from tests.guards.test_component_layout import NOT_PLACED

    unaccounted = sorted(set(ROOTS.values()) - PLACED - set(NOT_PLACED))
    assert unaccounted == []


def test_not_placed_has_no_stale_roots():
    from tests.guards.test_component_layout import NOT_PLACED

    assert sorted(set(NOT_PLACED) - set(ROOTS.values())) == []


def test_undecodable_module_raises_guard_scan_error_through_calls_scan_python(tmp_path: Path):
    import pytest

    (tmp_path / "test_bad.py").write_bytes(b"\xff\xfe")
    with pytest.raises(GuardScanError):
        _imported_roots(tmp_path / "test_bad.py")

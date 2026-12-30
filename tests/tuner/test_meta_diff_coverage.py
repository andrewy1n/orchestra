from __future__ import annotations

import ast
import json
import stat
import sys
from dataclasses import replace
from pathlib import Path
from textwrap import dedent

import pytest

from orchestra.config.project_config import ProjectConfig, load_project_config
from orchestra.tools import Git
from orchestra.tuner.meta.diff import changed_files
from orchestra.tuner.meta.diff_coverage import (
    DiffCoveragePlugin,
    FileCoverage,
    Stop,
    Uncovered,
    changed_branch_coverage,
    executable_lines,
)
from orchestra.tuner.meta.targets import MAX_TEST_FILES, select_test_targets
from orchestra.tuner.plugins.api import BuiltinPlugin, PluginContext
from orchestra.tuner.plugins.technique import validate_technique_result

BASE_APP = dedent(
    """\
    def legacy(value):
        if value:
            return "yes"
        return "no"
    """
)

SIGN_APP = BASE_APP + dedent(
    """\


    def sign(value):
        if value >= 0:
            return 1
        else:
            return -1
    """
)

PARSE_APP = BASE_APP + dedent(
    """\


    def parse(text):
        try:
            return int(text)
        except ValueError:
            return None
    """
)

SIGN_TESTS = dedent(
    """\
    from app import sign


    def test_sign_positive():
        assert sign(3) == 1


    def test_sign_negative():
        assert sign(-3) == -1
    """
)

SIGN_POSITIVE_ONLY_TESTS = dedent(
    """\
    from app import sign


    def test_sign_positive():
        assert sign(3) == 1
    """
)

PARSE_VALID_ONLY_TESTS = dedent(
    """\
    from app import parse


    def test_parse_valid():
        assert parse("4") == 4
    """
)


def _git(root: Path, *args: str) -> None:
    result = Git(root).run("-c", "user.name=meta", "-c", "user.email=meta@example.com", *args)
    assert result.returncode == 0, result.stderr


def _config_text(runner: list[str], extra: str = "") -> str:
    return f"[verify.unit]\nrunner = {json.dumps(runner)}\n{extra}"


def _pytest_runner() -> list[str]:
    return [
        sys.executable,
        "-m",
        "pytest",
        "-p",
        "no:cacheprovider",
        "-p",
        "no:rerunfailures",
        "{tests}",
        "--junitxml={report}",
    ]


def _make_repo(tmp_path: Path, config: str) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "app.py").write_text(BASE_APP, encoding="utf-8")
    (root / "orchestra.toml").write_text(config, encoding="utf-8")
    _commit(root, "base")
    _git(root, "checkout", "-q", "-b", "feature")
    return root


def _commit(root: Path, message: str) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message)


def _feature(root: Path, app: str, tests: str | None) -> None:
    (root / "app.py").write_text(app, encoding="utf-8")
    if tests is not None:
        (root / "tests").mkdir(exist_ok=True)
        (root / "tests" / "test_app.py").write_text(tests, encoding="utf-8")
    _commit(root, "feature")


def _context(root: Path) -> PluginContext:
    return PluginContext(
        root=root,
        stage="phase",
        revision="HEAD",
        base_revision="main",
        kind="deliver",
        domain="general",
    )


def _run(root: Path, plugin: DiffCoveragePlugin | None = None) -> tuple[str, dict[str, object]]:
    config = load_project_config(root)
    selected = plugin or DiffCoveragePlugin()
    assert isinstance(selected, BuiltinPlugin)
    result = validate_technique_result(selected, selected.run(config, _context(root)))
    return result.verdict, dict(result.output)


def _kinds(output: dict[str, object]) -> set[tuple[str, str]]:
    uncovered = output["uncovered"]
    assert isinstance(uncovered, list)
    found: set[tuple[str, str]] = set()
    for entry in uncovered:
        assert isinstance(entry, dict)
        location, kind = entry["location"], entry["kind"]
        assert isinstance(location, str)
        assert isinstance(kind, str)
        found.add((location, kind))
    return found


def _fake_interpreter(tmp_path: Path) -> Path:
    script = tmp_path / "fake-python"
    script.write_text(
        "#!/bin/sh\necho 'No module named coverage' >&2\nexit 1\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def test_covered_branches_of_changed_lines_pass(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, _config_text(_pytest_runner()))
    _feature(root, SIGN_APP, SIGN_TESTS)
    verdict, output = _run(root)
    assert verdict == "pass"
    assert output["executed_branches"] == 2
    assert output["total_changed_branches"] == 2
    assert output["uncovered"] == []


def test_uncovered_else_branch_of_a_changed_if_fails(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, _config_text(_pytest_runner()))
    _feature(root, SIGN_APP, SIGN_POSITIVE_ONLY_TESTS)
    verdict, output = _run(root)
    assert verdict == "fail"
    assert output["executed_branches"] == 1
    assert output["total_changed_branches"] == 2
    assert _kinds(output) == {("app.py:8", "else")}


def test_uncovered_except_handler_of_a_changed_try_fails(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, _config_text(_pytest_runner()))
    _feature(root, PARSE_APP, PARSE_VALID_ONLY_TESTS)
    verdict, output = _run(root)
    assert verdict == "fail"
    assert _kinds(output) == {("app.py:11", "except")}


def test_untouched_uncovered_code_is_ignored(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, _config_text(_pytest_runner()))
    _feature(root, SIGN_APP, SIGN_TESTS)
    verdict, output = _run(root)
    assert verdict == "pass"
    assert "legacy" not in json.dumps(output["uncovered"])


def test_diff_without_changed_source_lines_passes(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, _config_text(_pytest_runner()))
    (root / "tests").mkdir()
    (root / "tests" / "test_app.py").write_text(SIGN_TESTS, encoding="utf-8")
    (root / "notes.md").write_text("notes\n", encoding="utf-8")
    _commit(root, "tests only")
    verdict, output = _run(root)
    assert verdict == "pass"
    assert output["total_changed_branches"] == 0
    assert output["summary"] == "no changed executable source lines"


_FRONTEND_VITEST = "dashboard/frontend/src/theme.test.ts"
_FRONTEND_PLAYWRIGHT = "dashboard/frontend/e2e/app.spec.ts"
_FRONTEND_SOURCE = "dashboard/frontend/src/theme.ts"
_VITEST_BODY = (
    'import { expect, it } from "vitest";\n\nit("loads", () => {\n  expect(1).toBe(1);\n});\n'
)
_PLAYWRIGHT_BODY = (
    'import { expect, test } from "@playwright/test";\n\n'
    'test("opens", async ({ page }) => {\n  await expect(page).toHaveURL("/");\n});\n'
)


def _write_frontend(root: Path, files: dict[str, str]) -> None:
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")


@pytest.mark.parametrize(
    "files",
    [
        {_FRONTEND_VITEST: _VITEST_BODY},
        {_FRONTEND_PLAYWRIGHT: _PLAYWRIGHT_BODY},
        {_FRONTEND_SOURCE: "export const theme = 'dark';\n"},
        {
            _FRONTEND_SOURCE: "export const theme = 'dark';\n",
            _FRONTEND_VITEST: _VITEST_BODY,
        },
    ],
)
def test_frontend_only_diff_skips_as_unsupported(tmp_path: Path, files: dict[str, str]) -> None:
    root = _make_repo(tmp_path, _config_text(_pytest_runner()))
    _write_frontend(root, files)
    _commit(root, "frontend only")
    verdict, output = _run(root)
    assert verdict == "skip"
    assert output["summary"] == "not supported for this surface"
    assert output["uncovered"] == []


def test_mixed_python_and_frontend_diff_still_measures_python(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, _config_text(_pytest_runner()))
    _feature(root, SIGN_APP, SIGN_TESTS)
    _write_frontend(
        root,
        {
            _FRONTEND_SOURCE: "export const theme = 'dark';\n",
            _FRONTEND_VITEST: _VITEST_BODY,
        },
    )
    _commit(root, "frontend too")
    verdict, output = _run(root)
    assert verdict == "pass"
    assert output["executed_branches"] == 2
    assert output["total_changed_branches"] == 2
    assert output["uncovered"] == []


def test_missing_coverage_tool_skips_with_a_reason(tmp_path: Path) -> None:
    runner = [str(_fake_interpreter(tmp_path)), "-m", "pytest", "{tests}", "--junitxml={report}"]
    root = _make_repo(tmp_path, _config_text(runner))
    _feature(root, SIGN_APP, SIGN_TESTS)
    verdict, output = _run(root)
    assert verdict == "skip"
    assert output["summary"] == "coverage is not installed for the configured runner"
    assert output["uncovered"] == []


def test_runner_that_is_not_a_python_module_skips(tmp_path: Path) -> None:
    runner = ["pytest", "{tests}", "--junitxml={report}"]
    root = _make_repo(tmp_path, _config_text(runner))
    _feature(root, SIGN_APP, SIGN_TESTS)
    verdict, output = _run(root)
    assert verdict == "skip"
    assert output["summary"] == "the configured runner does not start a python module"


def test_changed_surface_without_tests_skips(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, _config_text(_pytest_runner()))
    _feature(root, SIGN_APP, None)
    verdict, output = _run(root)
    assert verdict == "skip"
    assert output["summary"] == "no tests found for the changed surface"


def test_supplied_coverage_json_is_read_without_running_tests(tmp_path: Path) -> None:
    report = tmp_path / "coverage.json"
    runner = [str(_fake_interpreter(tmp_path)), "-m", "pytest", "{tests}", "--junitxml={report}"]
    root = _make_repo(
        tmp_path,
        _config_text(
            runner, f"\n[verify.meta-diff-coverage]\ncoverage_json = {json.dumps(str(report))}\n"
        ),
    )
    _feature(root, SIGN_APP, SIGN_TESTS)
    report.write_text(
        json.dumps(
            {
                "files": {
                    "app.py": {
                        "executed_lines": [1, 2, 3, 4, 7, 8, 9],
                        "missing_lines": [11],
                        "executed_branches": [[8, 9]],
                        "missing_branches": [[8, 11]],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    verdict, output = _run(root)
    assert verdict == "fail"
    assert output["executed_branches"] == 1
    assert output["total_changed_branches"] == 2
    assert _kinds(output) == {("app.py:8", "else")}


def test_unreadable_supplied_coverage_json_raises(tmp_path: Path) -> None:
    missing = tmp_path / "absent.json"
    root = _make_repo(
        tmp_path,
        _config_text(
            _pytest_runner(),
            f"\n[verify.meta-diff-coverage]\ncoverage_json = {json.dumps(str(missing))}\n",
        ),
    )
    _feature(root, SIGN_APP, SIGN_TESTS)
    config = load_project_config(root)
    with pytest.raises(FileNotFoundError):
        DiffCoveragePlugin().run(config, _context(root))


def test_coverage_json_setting_must_be_a_path_string(tmp_path: Path) -> None:
    root = _make_repo(
        tmp_path,
        _config_text(
            _pytest_runner(),
            "\n[verify.meta-diff-coverage]\ncoverage_json = 3\n"
            '\n[checks.meta-diff-coverage]\nkind = "dynamic"\n'
            'plugin = "meta-diff-coverage"\ndisposition = "advise"\n',
        ),
    )
    config: ProjectConfig = load_project_config(root)
    with pytest.raises(ValueError, match="coverage_json"):
        DiffCoveragePlugin().validate_config(config)


SOURCE = dedent(
    """\
    def pick(value):
        if value:
            return 1
        else:
            return 2


    def drain(items):
        for item in items:
            print(item)
        try:
            return 1
        except KeyError:
            return 2
    """
)


def _tree() -> ast.Module:
    return ast.parse(SOURCE)


def test_executable_lines_are_statement_lines_without_docstrings() -> None:
    tree = ast.parse('"""doc"""\nx = 1\n\n\ndef f():\n    """doc"""\n    return x\n')
    assert executable_lines(tree) == frozenset({2, 5, 7})


def test_missing_else_arc_of_an_added_if_reports_else_once() -> None:
    coverage = FileCoverage(
        executed_lines=frozenset({1, 2, 3}),
        missing_lines=frozenset({5}),
        executed_arcs=frozenset({(2, 3)}),
        missing_branches=frozenset({(2, 5)}),
    )
    report = changed_branch_coverage("a.py", _tree(), coverage, frozenset({1, 2, 3, 5}))
    assert (report.executed_branches, report.total_changed_branches) == (1, 2)
    assert report.uncovered == (Uncovered("a.py", 2, "else"),)
    assert (report.changed_lines, report.executed_lines) == (4, 3)


def test_missing_if_body_arc_reports_if() -> None:
    coverage = FileCoverage(
        executed_lines=frozenset({1, 2, 5}),
        missing_lines=frozenset({3}),
        executed_arcs=frozenset({(2, 5)}),
        missing_branches=frozenset({(2, 3)}),
    )
    report = changed_branch_coverage("a.py", _tree(), coverage, frozenset({2}))
    assert report.uncovered == (Uncovered("a.py", 2, "if"),)
    assert (report.executed_branches, report.total_changed_branches) == (1, 2)


def test_missing_loop_arc_reports_loop() -> None:
    coverage = FileCoverage(
        executed_lines=frozenset({9}),
        missing_lines=frozenset({10}),
        executed_arcs=frozenset({(9, 11)}),
        missing_branches=frozenset({(9, 10)}),
    )
    report = changed_branch_coverage("a.py", _tree(), coverage, frozenset({9}))
    assert report.uncovered == (Uncovered("a.py", 9, "loop"),)


def test_unexecuted_lines_report_their_enclosing_branch_kind() -> None:
    coverage = FileCoverage(
        executed_lines=frozenset(),
        missing_lines=frozenset({3, 5, 9, 11, 14}),
        executed_arcs=frozenset(),
        missing_branches=frozenset(),
    )
    report = changed_branch_coverage("a.py", _tree(), coverage, frozenset({5, 9, 11, 14}))
    assert report.uncovered == (
        Uncovered("a.py", 5, "else"),
        Uncovered("a.py", 9, "line"),
        Uncovered("a.py", 11, "line"),
        Uncovered("a.py", 14, "except"),
    )


def test_lines_and_branches_outside_the_added_set_are_ignored() -> None:
    coverage = FileCoverage(
        executed_lines=frozenset({1}),
        missing_lines=frozenset({3, 5}),
        executed_arcs=frozenset(),
        missing_branches=frozenset({(2, 3), (2, 5)}),
    )
    report = changed_branch_coverage("a.py", _tree(), coverage, frozenset({1}))
    assert report.uncovered == ()
    assert report.total_changed_branches == 0


def _meta_table(runner: list[str]) -> str:
    return f"\n[verify.meta]\nrunner = {json.dumps(runner)}\n"


def test_meta_runner_replaces_the_unit_runner_when_measuring(tmp_path: Path) -> None:
    unit = ["pytest", "{tests}", "--junitxml={report}"]
    root = _make_repo(tmp_path, _config_text(unit, _meta_table(_pytest_runner())))
    _feature(root, SIGN_APP, SIGN_TESTS)
    verdict, output = _run(root)
    assert verdict == "pass"
    assert output["total_changed_branches"] == 2


def test_unit_runner_is_used_without_a_meta_runner(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, _config_text(["pytest", "{tests}", "--junitxml={report}"]))
    _feature(root, SIGN_APP, SIGN_TESTS)
    verdict, output = _run(root)
    assert verdict == "skip"
    assert output["summary"] == "the configured runner does not start a python module"


def test_meta_runner_that_is_not_a_python_module_skips(tmp_path: Path) -> None:
    meta = ["pytest", "{tests}", "--junitxml={report}"]
    root = _make_repo(tmp_path, _config_text(_pytest_runner(), _meta_table(meta)))
    _feature(root, SIGN_APP, SIGN_TESTS)
    verdict, output = _run(root)
    assert verdict == "skip"
    assert output["summary"] == "the configured runner does not start a python module"


def test_execution_definition_follows_the_meta_runner(tmp_path: Path) -> None:
    unit = ["python", "-m", "pytest", "{tests}", "{report}"]
    root = _make_repo(tmp_path, _config_text(unit, _meta_table(_pytest_runner())))
    plugin = DiffCoveragePlugin()
    config = load_project_config(root)
    without = replace(config, verify_config={})
    assert plugin.execution_definition(config)["runner_argv"] == _pytest_runner()
    assert plugin.execution_definition(without)["runner_argv"] == unit
    assert plugin.execution_definition(config) != plugin.execution_definition(without)


def test_validate_config_rejects_an_invalid_meta_runner(tmp_path: Path) -> None:
    root = _make_repo(
        tmp_path,
        _config_text(
            _pytest_runner(),
            _meta_table(["pytest"])
            + '\n[checks.meta-diff-coverage]\nkind = "dynamic"\n'
            + 'plugin = "meta-diff-coverage"\ndisposition = "advise"\n',
        ),
    )
    with pytest.raises(ValueError, match=r"verify\.meta"):
        DiffCoveragePlugin().validate_config(load_project_config(root))


def test_validate_config_requires_advisory_disposition(tmp_path: Path) -> None:
    root = _make_repo(
        tmp_path,
        _config_text(
            _pytest_runner(),
            '\n[checks.meta-diff-coverage]\nkind = "dynamic"\n'
            'plugin = "meta-diff-coverage"\ndisposition = "block"\n',
        ),
    )
    with pytest.raises(ValueError, match="disposition"):
        DiffCoveragePlugin().validate_config(load_project_config(root))


def test_timed_out_coverage_run_is_an_error(tmp_path: Path) -> None:
    script = tmp_path / "slow-python"
    script.write_text(
        '#!/bin/sh\ncase "$*" in *--version*) exit 0;; esac\nexec sleep 30\n', encoding="utf-8"
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    runner = [str(script), "-m", "pytest", "{tests}", "--junitxml={report}"]
    root = _make_repo(tmp_path, _config_text(runner))
    _feature(root, SIGN_APP, SIGN_TESTS)
    measured = DiffCoveragePlugin().measure(
        load_project_config(root),
        _context(root),
        changed_files(root, "main", "HEAD"),
        ["app.py"],
        timeout=1.0,
    )
    assert isinstance(measured, Stop)
    assert measured.verdict == "error"
    assert "timed out" in measured.reason


PKG_APP = "def double(value):\n    return value * 2\n"
PKG_APP_CHANGED = "def double(value):\n    return value * 3\n"
PKG_OTHER = "def label(value):\n    return str(value)\n"
PKG_OTHER_CHANGED = "def label(value):\n    return repr(value)\n"


def _selection_repo(tmp_path: Path, tests: dict[str, str], changed: dict[str, str]) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    base = {"pkg/app.py": PKG_APP, "pkg/other.py": PKG_OTHER, **tests}
    for name, body in base.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    _commit(root, "base")
    _git(root, "checkout", "-q", "-b", "feature")
    for name, body in changed.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    _commit(root, "feature")
    return root


def _selected(root: Path, sources: list[str], limit: int = MAX_TEST_FILES) -> tuple[list[str], int]:
    selection = select_test_targets(
        root, changed_files(root, "main", "HEAD"), sources, ("tests",), limit=limit
    )
    return list(selection.files), selection.dropped


def test_selection_picks_the_test_that_imports_the_changed_module(tmp_path: Path) -> None:
    root = _selection_repo(
        tmp_path,
        {
            "tests/pkg/test_uses_app.py": "from pkg.app import double\n",
            "tests/pkg/test_uses_other.py": "from pkg.other import label\n",
        },
        {"pkg/app.py": PKG_APP_CHANGED},
    )
    assert _selected(root, ["pkg/app.py"]) == (["tests/pkg/test_uses_app.py"], 0)


def test_selection_matches_the_package_import_form(tmp_path: Path) -> None:
    root = _selection_repo(
        tmp_path,
        {
            "tests/pkg/test_plain.py": "from pkg import other, app\n",
            "tests/pkg/test_wrapped.py": "from pkg import (\n    other,\n    app as application,\n)\n",
            "tests/pkg/test_unrelated.py": "from pkg import other\n",
        },
        {"pkg/app.py": PKG_APP_CHANGED},
    )
    assert _selected(root, ["pkg/app.py"])[0] == [
        "tests/pkg/test_plain.py",
        "tests/pkg/test_wrapped.py",
    ]


def test_selection_does_not_confuse_a_module_with_a_longer_sibling_name(tmp_path: Path) -> None:
    root = _selection_repo(
        tmp_path,
        {"tests/pkg/test_sibling.py": "import pkg.app_extra\n"},
        {"pkg/app.py": PKG_APP_CHANGED},
    )
    assert _selected(root, ["pkg/app.py"]) == ([], 0)


def test_selection_matches_a_test_named_after_the_changed_module(tmp_path: Path) -> None:
    root = _selection_repo(
        tmp_path,
        {
            "tests/pkg/test_app_edge_cases.py": "def test_x() -> None:\n    pass\n",
            "tests/pkg/test_application.py": "def test_z() -> None:\n    pass\n",
        },
        {"pkg/app.py": PKG_APP_CHANGED},
    )
    assert _selected(root, ["pkg/app.py"])[0] == ["tests/pkg/test_app_edge_cases.py"]


def test_selection_always_includes_diffed_test_files_but_not_conftest(tmp_path: Path) -> None:
    root = _selection_repo(
        tmp_path,
        {"tests/pkg/test_uses_other.py": "from pkg.other import label\n"},
        {
            "pkg/app.py": PKG_APP_CHANGED,
            "tests/pkg/test_new.py": "def test_new() -> None:\n    pass\n",
            "tests/pkg/conftest.py": "",
        },
    )
    assert _selected(root, ["pkg/app.py"]) == (["tests/pkg/test_new.py"], 0)


def test_selection_prefers_tests_matching_more_changed_modules_when_capped(
    tmp_path: Path,
) -> None:
    root = _selection_repo(
        tmp_path,
        {
            "tests/pkg/test_a_one.py": "from pkg.app import double\n",
            "tests/pkg/test_b_both.py": "from pkg.app import double\nfrom pkg.other import label\n",
            "tests/pkg/test_c_one.py": "from pkg.other import label\n",
            "tests/pkg/test_d_one.py": "from pkg.app import double\n",
        },
        {"pkg/app.py": PKG_APP_CHANGED, "pkg/other.py": PKG_OTHER_CHANGED},
    )
    files, dropped = _selected(root, ["pkg/app.py", "pkg/other.py"], limit=2)
    assert files == ["tests/pkg/test_b_both.py", "tests/pkg/test_a_one.py"]
    assert dropped == 2


def test_selection_cap_counts_diffed_tests_and_reports_the_overflow(tmp_path: Path) -> None:
    root = _selection_repo(
        tmp_path,
        {"tests/pkg/test_uses_app.py": "from pkg.app import double\n"},
        {
            "pkg/app.py": PKG_APP_CHANGED,
            "tests/pkg/test_new_a.py": "",
            "tests/pkg/test_new_b.py": "",
        },
    )
    files, dropped = _selected(root, ["pkg/app.py"], limit=2)
    assert files == ["tests/pkg/test_new_a.py", "tests/pkg/test_new_b.py"]
    assert dropped == 1


def test_selection_summary_names_the_dropped_count(tmp_path: Path) -> None:
    root = _selection_repo(
        tmp_path,
        {"tests/pkg/test_a.py": "import pkg.app\n", "tests/pkg/test_b.py": "import pkg.app\n"},
        {"pkg/app.py": PKG_APP_CHANGED},
    )
    selection = select_test_targets(
        root, changed_files(root, "main", "HEAD"), ["pkg/app.py"], ("tests",), limit=1
    )
    assert selection.describe() == "1 test file selected, 1 more dropped by the 40-file cap"


def test_tests_that_reference_no_changed_module_skip_instead_of_running_a_directory(
    tmp_path: Path,
) -> None:
    root = _selection_repo(
        tmp_path,
        {
            "orchestra.toml": _config_text(_pytest_runner()),
            "tests/pkg/test_uses_other.py": "from pkg.other import label\n",
        },
        {"pkg/app.py": PKG_APP_CHANGED},
    )
    verdict, output = _run(root)
    assert verdict == "skip"
    assert output["summary"] == "no tests found for the changed surface"


def test_coverage_run_measures_only_the_selected_tests_and_reports_them(tmp_path: Path) -> None:
    root = _selection_repo(
        tmp_path,
        {
            "orchestra.toml": _config_text(_pytest_runner()),
            "tests/pkg/test_uses_app.py": (
                "from pkg.app import double\n\n\ndef test_double() -> None:\n"
                "    assert double(2) == 6\n"
            ),
            "tests/pkg/test_uses_other.py": (
                "def test_unrelated() -> None:\n    raise SystemExit('must not run')\n"
            ),
        },
        {"pkg/app.py": PKG_APP_CHANGED},
    )
    verdict, output = _run(root)
    assert verdict == "pass", output["summary"]
    assert output["tests_selected"] == ["tests/pkg/test_uses_app.py"]
    assert output["tests_dropped"] == 0
    assert "1 test file selected" in str(output["summary"])


def _write(root: Path, files: dict[str, str]) -> None:
    for name, body in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")


def test_test_trees_with_their_own_conftest_are_measured_together(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, _config_text(_pytest_runner()))
    _write(
        root,
        {
            "app.py": SIGN_APP,
            "tests/conftest.py": "POSITIVE = 3\n",
            "tests/test_top.py": "from conftest import POSITIVE\nfrom app import sign\n\n\n"
            "def test_positive():\n    assert sign(POSITIVE) == 1\n",
            "tests/nested/conftest.py": "NEGATIVE = -3\n",
            "tests/nested/test_nested.py": "from conftest import NEGATIVE\nfrom app import sign\n"
            "\n\ndef test_negative():\n    assert sign(NEGATIVE) == -1\n",
        },
    )
    _commit(root, "feature")

    verdict, output = _run(root)

    assert verdict == "pass"
    assert output["executed_branches"] == 2


def test_tests_that_cannot_be_collected_are_an_error_not_zero_coverage(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, _config_text(_pytest_runner()))
    _feature(root, SIGN_APP, "from app import missing\n")

    verdict, output = _run(root)

    assert verdict == "error"
    assert "could not run the tests" in str(output["summary"])

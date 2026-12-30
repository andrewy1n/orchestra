from __future__ import annotations

import os
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

from orchestra.canon.types import JsonObject
from orchestra.config.project_config import ProjectConfig
from orchestra.tools import Git, ProcessHandle
from orchestra.tuner.meta import base_replay
from orchestra.tuner.meta.base_replay import BaseReplayPlugin
from orchestra.tuner.plugins.api import PluginContext
from orchestra.tuner.plugins.runner import run_tests
from orchestra.tuner.plugins.technique import TechniqueResult, Verdict

BASE_APP = "def add(a, b):\n    return a - b\n"
HEAD_APP = "def add(a, b):\n    return a + b\n\n\ndef new_api():\n    return 1\n"

FAILS_ON_BASE = "from app import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"
ERRORS_ON_BASE = "from app import new_api\n\n\ndef test_new_api():\n    assert new_api() == 1\n"
PASSES_ON_BASE = "from app import add\n\n\ndef test_add_runs():\n    assert callable(add)\n"

RUNNER = [
    sys.executable,
    "-m",
    "pytest",
    "-p",
    "no:rerunfailures",
    "-p",
    "no:cacheprovider",
    "-o",
    "pythonpath=.",
    "-o",
    "junit_family=xunit1",
    "{tests}",
    "--junitxml={report}",
]


def _git(root: Path, *args: str) -> None:
    result = Git(root).run("-c", "user.name=meta", "-c", "user.email=meta@example.com", *args)
    assert result.returncode == 0, result.stderr


def _commit(root: Path, message: str) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message)


def _config(runner: list[str]) -> ProjectConfig:
    return ProjectConfig(
        runner=tuple(runner),
        land_adapter="none",
        land_configured=False,
        merge_policy="human",
        verify_config={},
        land_config={},
        replay_technique="unit",
        small_wave_budget_minutes=15,
    )


def _context(root: Path, kind: str = "deliver", domain: str = "general") -> PluginContext:
    return PluginContext(
        root=root,
        stage="phase",
        revision="HEAD",
        base_revision="main",
        phase_head="HEAD",
        kind=kind,
        domain=domain,
    )


def _make_repo(tmp_path: Path, tests: dict[str, str]) -> Path:
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    (root / "app.py").write_text(BASE_APP, encoding="utf-8")
    (root / "tests" / "test_existing.py").write_text(
        "def test_existing():\n    assert True\n", encoding="utf-8"
    )
    _commit(root, "base")
    _git(root, "checkout", "-q", "-b", "feature")
    (root / "app.py").write_text(HEAD_APP, encoding="utf-8")
    for name, body in tests.items():
        (root / "tests" / name).write_text(body, encoding="utf-8")
    _commit(root, "feature")
    return root


def _tests(result: TechniqueResult) -> JsonObject:
    tests = result.output["tests"]
    assert isinstance(tests, dict)
    return tests


def _worktree_list(root: Path) -> str:
    return Git(root).run("worktree", "list", "--porcelain").stdout


def _run(root: Path, kind: str = "deliver", domain: str = "general") -> TechniqueResult:
    result = BaseReplayPlugin().run(_config(RUNNER), _context(root, kind, domain))
    BaseReplayPlugin().validate_result(result)
    return result


def test_classifies_failing_erroring_and_passing_tests_on_base(tmp_path: Path) -> None:
    root = _make_repo(
        tmp_path,
        {
            "test_fails.py": FAILS_ON_BASE,
            "test_errors.py": ERRORS_ON_BASE,
            "test_passes.py": PASSES_ON_BASE,
        },
    )
    result = _run(root)
    assert _tests(result) == {
        "tests/test_errors.py": "error_on_base",
        "tests/test_fails.py::test_add": "assertion_failed_on_base",
        "tests/test_passes.py::test_add_runs": "passed_on_base",
    }
    assert result.output["passed_on_base"] == ["tests/test_passes.py::test_add_runs"]
    assert result.output["timed_out"] is False


def test_only_changed_test_files_run_on_base(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, {"test_fails.py": FAILS_ON_BASE})
    result = _run(root)
    assert set(_tests(result)) == {"tests/test_fails.py::test_add"}
    assert result.output["files"] == ["tests/test_fails.py"]


def test_modified_test_file_is_replayed(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, {})
    (root / "tests" / "test_existing.py").write_text(FAILS_ON_BASE, encoding="utf-8")
    _commit(root, "change test")
    assert _tests(_run(root)) == {"tests/test_existing.py::test_add": "assertion_failed_on_base"}


def test_no_test_diff_passes_with_note(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, {})
    result = _run(root, kind="repair")
    assert result.verdict == "pass"
    assert result.output["summary"] == "no test diff"
    assert result.output["tests"] == {}


_FRONTEND_VITEST = "dashboard/frontend/src/theme.test.ts"
_FRONTEND_VITEST_TSX = "dashboard/frontend/src/Widget.test.tsx"
_FRONTEND_PLAYWRIGHT = "dashboard/frontend/e2e/app.spec.ts"
_FRONTEND_SOURCE = "dashboard/frontend/src/theme.ts"
_VITEST_BODY = (
    'import { expect, it } from "vitest";\n\nit("loads", () => {\n  expect(1).toBe(1);\n});\n'
)
_PLAYWRIGHT_BODY = (
    'import { expect, test } from "@playwright/test";\n\n'
    'test("opens", async ({ page }) => {\n  await expect(page).toHaveURL("/");\n});\n'
)


def _frontend_repo(tmp_path: Path, files: dict[str, str], *, keep_app: bool = False) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "README.md").write_text("x\n", encoding="utf-8")
    if keep_app:
        (root / "app.py").write_text(BASE_APP, encoding="utf-8")
        tests = root / "tests"
        tests.mkdir()
        (tests / "test_existing.py").write_text(
            "def test_existing():\n    assert True\n", encoding="utf-8"
        )
    _commit(root, "base")
    _git(root, "checkout", "-q", "-b", "feature")
    if keep_app:
        (root / "app.py").write_text(HEAD_APP, encoding="utf-8")
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    _commit(root, "feature")
    return root


@pytest.mark.parametrize(
    ("path", "body"),
    [
        (_FRONTEND_VITEST, _VITEST_BODY),
        (_FRONTEND_VITEST_TSX, _VITEST_BODY),
        (_FRONTEND_PLAYWRIGHT, _PLAYWRIGHT_BODY),
    ],
)
def test_frontend_only_test_diff_skips_as_unsupported(tmp_path: Path, path: str, body: str) -> None:
    result = _run(_frontend_repo(tmp_path, {path: body}), kind="repair")
    assert result.verdict == "skip"
    assert result.output["summary"] == "not supported for this surface"
    assert result.output["tests"] == {}
    assert result.output["files"] == []


def test_frontend_only_source_diff_skips_as_unsupported(tmp_path: Path) -> None:
    result = _run(_frontend_repo(tmp_path, {_FRONTEND_SOURCE: "export const theme = 'dark';\n"}))
    assert result.verdict == "skip"
    assert result.output["summary"] == "not supported for this surface"


def test_mixed_python_and_frontend_tests_still_replays_python(tmp_path: Path) -> None:
    root = _frontend_repo(
        tmp_path,
        {"tests/test_fails.py": FAILS_ON_BASE, _FRONTEND_VITEST: _VITEST_BODY},
        keep_app=True,
    )
    result = _run(root)
    assert result.output["files"] == ["tests/test_fails.py"]
    assert _tests(result) == {"tests/test_fails.py::test_add": "assertion_failed_on_base"}


def test_deleted_test_file_is_not_a_test_diff(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, {})
    (root / "tests" / "test_existing.py").unlink()
    _commit(root, "drop test")
    assert _run(root).output["summary"] == "no test diff"


@pytest.mark.parametrize(
    ("kind", "domain", "tests", "expected"),
    [
        ("repair", "general", {"test_fails.py": FAILS_ON_BASE}, "pass"),
        ("repair", "general", {"test_passes.py": PASSES_ON_BASE}, "fail"),
        (
            "repair",
            "general",
            {"test_passes.py": PASSES_ON_BASE, "test_fails.py": FAILS_ON_BASE},
            "pass",
        ),
        ("repair", "general", {"test_errors.py": ERRORS_ON_BASE}, "pass"),
        ("deliver", "general", {"test_fails.py": FAILS_ON_BASE}, "pass"),
        ("deliver", "general", {"test_passes.py": PASSES_ON_BASE}, "fail"),
        (
            "deliver",
            "guard-security",
            {"test_passes.py": PASSES_ON_BASE, "test_fails.py": FAILS_ON_BASE},
            "fail",
        ),
        ("deliver", "refactor", {"test_passes.py": PASSES_ON_BASE}, "pass"),
        ("deliver", "refactor", {"test_fails.py": FAILS_ON_BASE}, "fail"),
        ("deliver", "refactor", {"test_errors.py": ERRORS_ON_BASE}, "fail"),
        (
            "deliver",
            "refactor",
            {"test_passes.py": PASSES_ON_BASE, "test_fails.py": FAILS_ON_BASE},
            "fail",
        ),
    ],
)
def test_verdict_follows_kind_and_domain(
    tmp_path: Path, kind: str, domain: str, tests: dict[str, str], expected: Verdict
) -> None:
    root = _make_repo(tmp_path, tests)
    assert _run(root, kind, domain).verdict == expected


def test_timeout_returns_error_and_reports_timed_out(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, {"test_fails.py": FAILS_ON_BASE})
    runner = [sys.executable, "-c", "import time; time.sleep(60)", "{tests}", "{report}"]
    result = BaseReplayPlugin(timeout=1.0).run(_config(runner), _context(root))
    assert result.verdict == "error"
    assert result.output["timed_out"] is True
    assert _tests(result) == {"tests/test_fails.py": "error_on_base"}
    assert "tests/test_fails.py" not in _worktree_list(root)


def test_runner_without_report_returns_error(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, {"test_fails.py": FAILS_ON_BASE})
    runner = [sys.executable, "-c", "raise SystemExit(3)", "{tests}", "{report}"]
    result = BaseReplayPlugin().run(_config(runner), _context(root))
    assert result.verdict == "error"
    assert result.output["timed_out"] is False


def test_worktree_is_removed_after_a_normal_run(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, {"test_fails.py": FAILS_ON_BASE})
    _run(root)
    assert _worktree_list(root).count("worktree ") == 1


def test_worktree_is_removed_when_the_runner_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_repo(tmp_path, {"test_fails.py": FAILS_ON_BASE})
    seen: list[Path] = []

    def boom(tree: Path | str, test_file: str, runner: object, timeout: float | None) -> object:
        del test_file, runner, timeout
        seen.append(Path(tree))
        raise RuntimeError("runner exploded")

    monkeypatch.setattr(base_replay, "run_file_cases", boom)
    with pytest.raises(RuntimeError, match="runner exploded"):
        BaseReplayPlugin().run(_config(RUNNER), _context(root))
    assert len(seen) == 1
    assert not seen[0].exists()
    assert _worktree_list(root).count("worktree ") == 1


def test_run_tests_timeout_marks_requested_ids_errored(tmp_path: Path) -> None:
    runner = [sys.executable, "-c", "import time; time.sleep(60)", "{tests}", "{report}"]
    assert run_tests(tmp_path, ["a", "b"], runner, timeout=1.0) == {
        "a": "errored",
        "b": "errored",
    }


def test_execution_definition_lists_runner_and_timeout() -> None:
    assert BaseReplayPlugin().execution_definition(_config(RUNNER)) == {
        "runner_argv": RUNNER,
        "timeout_seconds": 840.0,
    }


BROKEN_RUNNER = [sys.executable, "-c", "raise SystemExit(3)", "{tests}", "{report}"]


def _with_meta_runner(config: ProjectConfig, runner: list[str]) -> ProjectConfig:
    return replace(config, verify_config={"meta": {"runner": runner}})


def test_meta_runner_replaces_the_unit_runner_when_replaying(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, {"test_fails.py": FAILS_ON_BASE})
    config = _with_meta_runner(_config(BROKEN_RUNNER), RUNNER)
    result = BaseReplayPlugin().run(config, _context(root))
    assert result.verdict == "pass"
    assert _tests(result) == {"tests/test_fails.py::test_add": "assertion_failed_on_base"}


def test_unit_runner_is_used_without_a_meta_runner(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, {"test_fails.py": FAILS_ON_BASE})
    result = BaseReplayPlugin().run(_config(BROKEN_RUNNER), _context(root))
    assert result.verdict == "error"


def test_execution_definition_follows_the_meta_runner() -> None:
    config = _with_meta_runner(_config(BROKEN_RUNNER), RUNNER)
    plugin = BaseReplayPlugin()
    assert plugin.execution_definition(config)["runner_argv"] == RUNNER
    assert plugin.execution_definition(config) != plugin.execution_definition(
        _config(BROKEN_RUNNER)
    )


def test_validate_config_rejects_an_invalid_meta_runner() -> None:
    config = _with_meta_runner(_config(RUNNER), ["pytest"])
    with pytest.raises(ValueError, match=r"verify\.meta"):
        BaseReplayPlugin().validate_config(config)


def test_validate_config_requires_advisory_disposition() -> None:
    from orchestra.config.project_config import CheckSpec

    config = replace(
        _config(RUNNER),
        checks={
            "meta-base-replay": CheckSpec(
                id="meta-base-replay",
                kind="dynamic",
                plugin="meta-base-replay",
                disposition="surface",
            )
        },
    )
    with pytest.raises(ValueError, match="disposition"):
        BaseReplayPlugin().validate_config(config)


def test_validate_config_rejects_a_missing_advisory_check() -> None:
    with pytest.raises(ValueError, match="no check"):
        BaseReplayPlugin().validate_config(_config(RUNNER))


OLD_FAILS_ON_BASE = "from app import add\n\n\ndef test_old():\n    assert add(1, 2) == 3\n"
TWO_BASE = OLD_FAILS_ON_BASE + "\n\ndef test_changed():\n    assert True\n"
TWO_HEAD = TWO_BASE.replace("assert True", "assert callable(add)")


def _modified_repo(
    tmp_path: Path, base_test: str, head_test: str, name: str = "test_two.py"
) -> Path:
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    (root / "app.py").write_text(BASE_APP, encoding="utf-8")
    (root / "tests" / name).write_text(base_test, encoding="utf-8")
    _commit(root, "base")
    _git(root, "checkout", "-q", "-b", "feature")
    (root / "app.py").write_text(HEAD_APP, encoding="utf-8")
    (root / "tests" / name).write_text(head_test, encoding="utf-8")
    _commit(root, "feature")
    return root


def test_modified_file_judges_only_the_changed_test(tmp_path: Path) -> None:
    root = _modified_repo(tmp_path, TWO_BASE, TWO_HEAD)
    assert _tests(_run(root)) == {"tests/test_two.py::test_changed": "passed_on_base"}


def test_unchanged_failing_test_does_not_hide_a_repair_regression_test(tmp_path: Path) -> None:
    root = _modified_repo(tmp_path, TWO_BASE, TWO_HEAD)
    assert _run(root, kind="repair").verdict == "fail"


def test_changed_class_body_judges_the_whole_file(tmp_path: Path) -> None:
    base = "class TestA:\n    value = 1\n\n    def test_one(self):\n        assert True\n"
    root = _modified_repo(tmp_path, base, base.replace("value = 1", "value = 2"), "test_cls.py")
    assert set(_tests(_run(root))) == {"tests/test_cls.py::TestA::test_one"}


def test_modified_file_with_a_syntax_error_is_an_error_on_base(tmp_path: Path) -> None:
    root = _modified_repo(tmp_path, TWO_BASE, TWO_HEAD + "\ndef broken(:\n")
    assert _tests(_run(root)) == {"tests/test_two.py": "error_on_base"}


def test_run_tests_kills_the_runner_group_when_the_wait_is_interrupted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid_file = tmp_path / "pid"
    script = (
        "import os, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(60)\n"
    )
    runner = [sys.executable, "-c", script, "{tests}", "{report}"]
    real_wait = ProcessHandle.wait

    def interrupted(self: ProcessHandle, timeout: float | None = None) -> int:
        deadline = time.monotonic() + 10
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        if timeout is not None:
            raise KeyboardInterrupt
        return real_wait(self, timeout)

    monkeypatch.setattr(ProcessHandle, "wait", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run_tests(tmp_path, ["a"], runner, timeout=30.0)
    child = int(pid_file.read_text(encoding="utf-8"))
    deadline = time.monotonic() + 5
    alive = True
    while alive and time.monotonic() < deadline:
        try:
            os.kill(child, 0)
            time.sleep(0.05)
        except ProcessLookupError:
            alive = False
    assert not alive


PARAM_BASE = (
    "import pytest\nfrom app import add\n\nCASES = [(1, 2)]\n\n\n"
    "@pytest.mark.parametrize(('a', 'b'), CASES)\ndef test_sum(a, b):\n    assert add(a, b) == 3\n"
    "\n\ndef test_other():\n    assert callable(add)\n"
)


def test_change_outside_every_test_judges_the_whole_file(tmp_path: Path) -> None:
    root = _modified_repo(tmp_path, PARAM_BASE, PARAM_BASE.replace("[(1, 2)]", "[(1, 2), (2, 3)]"))
    judged = {node.split("[")[0] for node in _tests(_run(root))}
    assert judged == {"tests/test_two.py::test_sum", "tests/test_two.py::test_other"}


def test_repair_that_changes_only_comments_judges_nothing_and_fails(tmp_path: Path) -> None:
    root = _modified_repo(tmp_path, TWO_BASE, TWO_BASE + "\n# note\n")
    result = _run(root, kind="repair")
    assert result.verdict == "fail"
    assert _tests(result) == {}


def test_source_module_named_like_a_test_is_not_replayed(tmp_path: Path) -> None:
    root = _modified_repo(tmp_path, TWO_BASE, TWO_HEAD)
    (root / "pkg").mkdir()
    (root / "pkg" / "test_helpers.py").write_text("VALUE = 1\n", encoding="utf-8")
    _commit(root, "add helper module")
    result = _run(root)
    assert result.output["files"] == ["tests/test_two.py"]


def test_test_roots_follow_the_pytest_testpaths(tmp_path: Path) -> None:
    root = _modified_repo(tmp_path, TWO_BASE, TWO_HEAD)
    (root / "pytest.ini").write_text("[pytest]\ntestpaths = suite\n", encoding="utf-8")
    _commit(root, "configure roots")
    assert _run(root).output["files"] == []


MARKED_BASE = (
    "import pytest\nfrom app import add\n\npytestmark = pytest.mark.skip(reason='x')\n\n\n"
    "def test_one():\n    assert add(1, 2) == 3\n\n\ndef test_two():\n    assert callable(add)\n"
)


def test_deleting_a_module_level_statement_judges_the_whole_file(tmp_path: Path) -> None:
    head = MARKED_BASE.replace("pytestmark = pytest.mark.skip(reason='x')\n\n\n", "\n")
    root = _modified_repo(tmp_path, MARKED_BASE, head)
    judged = {node.split("[")[0] for node in _tests(_run(root))}
    assert judged == {"tests/test_two.py::test_one", "tests/test_two.py::test_two"}


def test_deleting_a_line_inside_a_test_judges_only_that_test(tmp_path: Path) -> None:
    base = (
        "from app import add\n\n\ndef test_one():\n    value = add(1, 2)\n    assert value == 3\n"
        "\n\ndef test_two():\n    assert callable(add)\n"
    )
    head = base.replace("    value = add(1, 2)\n", "").replace("value == 3", "add(1, 2) == 3")
    root = _modified_repo(tmp_path, base, head)
    assert set(_tests(_run(root))) == {"tests/test_two.py::test_one"}


def test_deleting_a_fixture_next_to_a_test_judges_the_whole_file(tmp_path: Path) -> None:
    base = (
        "import pytest\nfrom app import add\n\n\ndef test_one():\n    assert add(1, 2) == 3\n\n\n"
        "def test_two():\n    assert callable(add)\n\n\n@pytest.fixture\ndef helper():\n    return 1\n"
    )
    head = base.split("\n\n\n@pytest.fixture")[0] + "\n"
    root = _modified_repo(tmp_path, base, head)
    judged = set(_tests(_run(root)))
    assert judged == {"tests/test_two.py::test_one", "tests/test_two.py::test_two"}


def test_replacing_code_inside_a_test_with_a_comment_judges_only_that_test(tmp_path: Path) -> None:
    base = (
        "from app import add\n\n\ndef test_one():\n    value = add(1, 2)\n    assert value == 3\n"
        "\n\ndef test_two():\n    assert callable(add)\n"
    )
    head = base.replace("    value = add(1, 2)\n", "    # compute below\n").replace(
        "assert value == 3", "assert add(1, 2) == 3"
    )
    root = _modified_repo(tmp_path, base, head)
    assert set(_tests(_run(root))) == {"tests/test_two.py::test_one"}


def test_replacing_a_module_level_statement_with_a_comment_judges_the_whole_file(
    tmp_path: Path,
) -> None:
    base = MARKED_BASE
    head = base.replace("pytestmark = pytest.mark.skip(reason='x')", "# no longer skipped")
    root = _modified_repo(tmp_path, base, head)
    judged = {node.split("[")[0] for node in _tests(_run(root))}
    assert judged == {"tests/test_two.py::test_one", "tests/test_two.py::test_two"}

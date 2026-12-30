from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import pytest

from orchestra.canon.types import JsonObject
from orchestra.config.project_config import ProjectConfig
from orchestra.tools import Git, ToolError
from orchestra.tuner.authoring.lint import find_no_assert
from orchestra.tuner.meta.churn import ChurnAuditPlugin
from orchestra.tuner.plugins.api import BuiltinPlugin, PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult


def _git(root: Path, *args: str) -> str:
    result = Git(root).run("-c", "user.name=meta", "-c", "user.email=meta@example.com", *args)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _write(root: Path, files: Mapping[str, str | None]) -> None:
    for name, text in files.items():
        path = root / name
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _commit(root: Path, message: str) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message)


def _config() -> ProjectConfig:
    return ProjectConfig(
        runner=("pytest",),
        land_adapter="none",
        land_configured=False,
        merge_policy="human",
        verify_config={},
        land_config={},
        replay_technique="unit",
        small_wave_budget_minutes=15,
    )


def _audit(
    tmp_path: Path, base: Mapping[str, str | None], head: Mapping[str, str | None]
) -> TechniqueResult:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _write(root, {"README.md": "x\n", **base})
    _commit(root, "base")
    _git(root, "checkout", "-q", "-b", "feature")
    _write(root, head)
    _commit(root, "head")
    context = PluginContext(
        root=root,
        stage="phase",
        revision=_git(root, "rev-parse", "HEAD"),
        base_revision="main",
        phase_head="HEAD",
        kind="deliver",
        domain="general",
    )
    plugin = ChurnAuditPlugin()
    result = plugin.run(_config(), context)
    plugin.validate_result(result)
    return result


def _list(result: TechniqueResult, key: str) -> list[str]:
    value = result.output[key]
    assert isinstance(value, list)
    return [item for item in value if isinstance(item, str)]


def _others_empty(result: TechniqueResult, key: str) -> None:
    for other in ("deleted_tests", "new_skips", "no_assert_tests", "mock_heavy_tests"):
        if other != key:
            assert result.output[other] == [], other


BASE_TESTS = (
    "def test_keep():\n    assert 1\n\n\n"
    "def test_drop():\n    assert 1\n\n\n"
    "def test_old_name():\n    assert 1\n\n\n"
    "class TestBox:\n"
    "    def test_open(self):\n        assert 1\n\n"
    "    def test_shut(self):\n        assert 1\n"
)
HEAD_TESTS = (
    "def test_keep():\n    assert 1\n\n\n"
    "def test_new_name():\n    assert 1\n\n\n"
    "class TestBox:\n"
    "    def test_open(self):\n        assert 1\n"
)


def test_deleted_tests_lists_removed_renamed_and_whole_deleted_files(tmp_path: Path) -> None:
    result = _audit(
        tmp_path,
        {
            "tests/test_box.py": BASE_TESTS,
            "tests/test_gone.py": "def test_gone():\n    assert 1\n\n\nclass TestGone:\n    pass\n",
        },
        {"tests/test_box.py": HEAD_TESTS, "tests/test_gone.py": None},
    )
    assert result.verdict == "fail"
    assert _list(result, "deleted_tests") == [
        "tests/test_box.py::TestBox::test_shut",
        "tests/test_box.py::test_drop",
        "tests/test_box.py::test_old_name",
        "tests/test_gone.py::TestGone",
        "tests/test_gone.py::test_gone",
    ]
    _others_empty(result, "deleted_tests")


def test_deleted_tests_keys_a_moved_test_by_its_path(tmp_path: Path) -> None:
    result = _audit(
        tmp_path,
        {"tests/test_a.py": "def test_moved():\n    assert 1\n"},
        {"tests/test_a.py": None, "tests/test_b.py": "def test_moved():\n    assert 1\n"},
    )
    assert result.output["deleted_tests"] == ["tests/test_a.py::test_moved"]


def test_a_same_named_test_in_another_file_does_not_hide_a_deletion(tmp_path: Path) -> None:
    result = _audit(
        tmp_path,
        {
            "tests/test_a.py": "def test_same():\n    assert 1\n",
            "tests/test_b.py": "def test_other():\n    assert 1\n",
        },
        {
            "tests/test_a.py": "def test_kept():\n    assert 1\n",
            "tests/test_b.py": "def test_other():\n    assert 1\n\n\ndef test_same():\n    assert 1\n",
        },
    )
    assert result.output["deleted_tests"] == ["tests/test_a.py::test_same"]


def test_new_skips_reports_added_skip_markers_and_calls_only(tmp_path: Path) -> None:
    base = (
        "import pytest\n\n\n"
        "@pytest.mark.skip(reason='old')\n"
        "def test_old_skip():\n    assert 1\n\n\n"
        "def test_plain():\n    assert 1\n"
    )
    head = (
        "import pytest\n\n\n"
        "@pytest.mark.skip(reason='old but reworded')\n"
        "def test_old_skip():\n    assert 1\n\n\n"
        "@pytest.mark.skip(reason='new')\n"
        "def test_a():\n    assert 1\n\n\n"
        "@pytest.mark.skipif(True, reason='new')\n"
        "def test_b():\n    assert 1\n\n\n"
        "@pytest.mark.xfail\n"
        "def test_c():\n    assert 1\n\n\n"
        "def test_d():\n    pytest.skip('later')\n    assert 1\n\n\n"
        "def test_plain():\n    assert 1\n\n\n"
        "TEXT = '@pytest.mark.skip'\n"
        "# pytest.skip('comment')\n"
    )
    result = _audit(tmp_path, {"tests/test_s.py": base}, {"tests/test_s.py": head})
    assert result.verdict == "fail"
    assert _list(result, "new_skips") == [
        "tests/test_s.py:9: @pytest.mark.skip(reason='new')",
        "tests/test_s.py:14: @pytest.mark.skipif(True, reason='new')",
        "tests/test_s.py:19: @pytest.mark.xfail",
        "tests/test_s.py:25: pytest.skip('later')",
    ]
    _others_empty(result, "new_skips")


def test_no_assert_tests_reports_new_assertionless_tests_not_existing_ones(
    tmp_path: Path,
) -> None:
    base = "def test_legacy():\n    value = 1\n"
    head = (
        "import pytest\n\n\n"
        "def test_legacy():\n    value = 2\n\n\n"
        "def test_empty():\n    value = 1\n\n\n"
        "def test_asserts():\n    assert 1\n\n\n"
        "def test_raises():\n    with pytest.raises(ValueError):\n        int('x')\n\n\n"
        "class TestBox:\n    def test_empty(self):\n        value = 1\n"
    )
    result = _audit(tmp_path, {"tests/test_n.py": base}, {"tests/test_n.py": head})
    assert result.verdict == "fail"
    assert _list(result, "no_assert_tests") == [
        "tests/test_n.py::TestBox::test_empty",
        "tests/test_n.py::test_empty",
    ]
    _others_empty(result, "no_assert_tests")


def test_assert_helpers_count_as_assertions(tmp_path: Path) -> None:
    head = (
        "def assert_ok(value):\n    assert value\n\n\n"
        "def _assert_fine(value):\n    assert value\n\n\n"
        "def test_helper():\n    assert_ok(1)\n\n\n"
        "def test_private_helper():\n    _assert_fine(1)\n\n\n"
        "def test_method_helper(box):\n    box.assert_open()\n"
    )
    result = _audit(tmp_path, {}, {"tests/test_h.py": head})
    assert result.verdict == "pass"
    assert result.output["no_assert_tests"] == []


def test_find_no_assert_accepts_assert_helper_calls(tmp_path: Path) -> None:
    path = tmp_path / "test_h.py"
    path.write_text(
        "def test_helper():\n    assert_ok(1)\n\n\ndef test_bare():\n    value = 1\n",
        encoding="utf-8",
    )
    assert find_no_assert([path]) == ["test_bare"]


KEEP_X = "def test_x():\n    assert 1\n\n\n"
MODULE = "orchestra_pkg/service.py"
SERVICE = "def run():\n    return 1\n"
PATCHES = (
    "from unittest import mock\n\n\n"
    "def test_heavy(monkeypatch):\n"
    "    monkeypatch.setattr('orchestra_pkg.service.run', lambda: 2)\n"
    "    monkeypatch.setattr('orchestra_pkg.service.other', lambda: 2)\n"
    "    with mock.patch('orchestra_pkg.service.third'):\n"
    "        assert 1\n\n\n"
    "def test_light(monkeypatch):\n"
    "    monkeypatch.setattr('orchestra_pkg.service.run', lambda: 2)\n"
    "    monkeypatch.setattr('orchestra_pkg.service.other', lambda: 2)\n"
    "    assert 1\n\n\n"
    "def test_elsewhere(monkeypatch):\n"
    "    monkeypatch.setattr('os.getcwd', lambda: '')\n"
    "    monkeypatch.setattr('os.getpid', lambda: 1)\n"
    "    monkeypatch.setattr('os.getuid', lambda: 1)\n"
    "    assert 1\n"
)


def test_mock_heavy_tests_reports_new_tests_patching_changed_modules_at_threshold(
    tmp_path: Path,
) -> None:
    result = _audit(
        tmp_path,
        {MODULE: SERVICE, "tests/test_p.py": "def test_x():\n    assert 1\n"},
        {MODULE: SERVICE + "\n\ndef extra():\n    return 2\n", "tests/test_p.py": KEEP_X + PATCHES},
    )
    assert result.verdict == "fail"
    assert _list(result, "mock_heavy_tests") == [
        "tests/test_p.py::test_heavy: 3 patches of changed modules (orchestra_pkg.service)"
    ]
    _others_empty(result, "mock_heavy_tests")


def test_mock_heavy_tests_ignores_patches_of_modules_unchanged_in_the_diff(
    tmp_path: Path,
) -> None:
    result = _audit(
        tmp_path,
        {MODULE: SERVICE, "tests/test_p.py": "def test_x():\n    assert 1\n"},
        {"tests/test_p.py": KEEP_X + PATCHES},
    )
    assert result.verdict == "pass"


def test_clean_test_diff_passes_with_empty_lists(tmp_path: Path) -> None:
    result = _audit(tmp_path, {}, {"tests/test_ok.py": "def test_ok():\n    assert 1\n"})
    assert result.verdict == "pass"
    for key in ("deleted_tests", "new_skips", "no_assert_tests", "mock_heavy_tests"):
        assert result.output[key] == []


def test_diff_without_test_files_skips_with_reason(tmp_path: Path) -> None:
    result = _audit(tmp_path, {MODULE: SERVICE}, {MODULE: SERVICE + "\nX = 1\n"})
    assert result.verdict == "skip"
    assert result.output["reason"] == "no test diff"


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


@pytest.mark.parametrize(
    ("path", "body"),
    [
        (_FRONTEND_VITEST, _VITEST_BODY),
        (_FRONTEND_VITEST_TSX, _VITEST_BODY),
        (_FRONTEND_PLAYWRIGHT, _PLAYWRIGHT_BODY),
    ],
)
def test_frontend_only_test_diff_skips_as_unsupported(tmp_path: Path, path: str, body: str) -> None:
    result = _audit(tmp_path, {}, {path: body})
    assert result.verdict == "skip"
    assert result.output["reason"] == "not supported for this surface"
    assert result.output["summary"] == "not supported for this surface"


def test_frontend_only_source_diff_skips_as_unsupported(tmp_path: Path) -> None:
    result = _audit(
        tmp_path,
        {_FRONTEND_SOURCE: "export const theme = 'light';\n"},
        {_FRONTEND_SOURCE: "export const theme = 'dark';\n"},
    )
    assert result.verdict == "skip"
    assert result.output["reason"] == "not supported for this surface"


def test_deleted_frontend_test_skips_as_unsupported(tmp_path: Path) -> None:
    result = _audit(tmp_path, {_FRONTEND_VITEST: _VITEST_BODY}, {_FRONTEND_VITEST: None})
    assert result.verdict == "skip"
    assert result.output["reason"] == "not supported for this surface"


def test_mixed_python_and_frontend_tests_still_audits_python(tmp_path: Path) -> None:
    result = _audit(
        tmp_path,
        {
            "tests/test_box.py": "def test_keep():\n    assert 1\n\n\ndef test_drop():\n    assert 1\n"
        },
        {
            "tests/test_box.py": "def test_keep():\n    assert 1\n",
            _FRONTEND_VITEST: _VITEST_BODY,
        },
    )
    assert result.verdict == "fail"
    assert result.output["deleted_tests"] == ["tests/test_box.py::test_drop"]


def test_mixed_python_source_and_frontend_without_python_tests_skips_as_unsupported(
    tmp_path: Path,
) -> None:
    result = _audit(
        tmp_path,
        {MODULE: SERVICE, _FRONTEND_SOURCE: "export const theme = 'light';\n"},
        {MODULE: SERVICE + "\nX = 1\n", _FRONTEND_SOURCE: "export const theme = 'dark';\n"},
    )
    assert result.verdict == "skip"
    assert result.output["reason"] == "not supported for this surface"


def test_unreadable_base_raises_instead_of_passing(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _write(root, {"tests/test_a.py": "def test_a():\n    assert 1\n"})
    _commit(root, "base")
    context = PluginContext(
        root=root,
        stage="phase",
        revision="x",
        base_revision="missing",
        phase_head="HEAD",
        kind="deliver",
        domain="general",
    )
    with pytest.raises(ToolError, match="missing"):
        ChurnAuditPlugin().run(_config(), context)


def test_validate_result_rejects_verdict_that_hides_findings() -> None:
    output: JsonObject = {
        "deleted_tests": ["a"],
        "new_skips": [],
        "no_assert_tests": [],
        "mock_heavy_tests": [],
    }
    with pytest.raises(ValueError, match="does not match"):
        ChurnAuditPlugin().validate_result(TechniqueResult(verdict="pass", output=output))


def test_plugin_satisfies_the_builtin_plugin_protocol() -> None:
    plugin = ChurnAuditPlugin()
    assert isinstance(plugin, BuiltinPlugin)
    assert plugin.plugin_id == "meta-test-churn"

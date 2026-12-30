from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.config.project_config import ProjectConfigError, load_project_config
from orchestra.tools import Git
from orchestra.tuner.meta.paths import matches_any
from orchestra.tuner.meta.trust_surface import TrustSurfacePlugin
from orchestra.tuner.plugins.api import BuiltinPlugin, PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult

ORCHESTRA_TOML = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[verification.trust_surface]
paths = ["ci/**", "baselines/*.json"]
"""

PYPROJECT = """\
[tool.basedpyright]
typeCheckingMode = "standard"
include = ["orchestra"]
reportExplicitAny = "error"

[tool.ruff]
line-length = 100

[tool.ruff.lint]
select = ["E", "F"]
ignore = ["E501"]
"""

NOQA = "#" + " noqa"
BARE_PYRIGHT_IGNORE = "#" + " pyright: ignore"
OLD_DEBT = "value = missing  # noqa\n"


def _git(root: Path, *args: str) -> str:
    result = Git(root).run("-c", "user.name=meta", "-c", "user.email=meta@example.com", *args)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _commit(root: Path, message: str) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "ci").mkdir(parents=True)
    (root / "baselines").mkdir()
    _git(tmp_path, "init", "-q", "-b", "main", str(root))
    (root / "orchestra.toml").write_text(ORCHESTRA_TOML, encoding="utf-8")
    (root / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (root / "ci" / "run.sh").write_text("echo ci\n", encoding="utf-8")
    (root / "docs.md").write_text("docs\n", encoding="utf-8")
    (root / "legacy.py").write_text(OLD_DEBT, encoding="utf-8")
    _commit(root, "base")
    _git(root, "checkout", "-q", "-b", "feature")
    return root


def _run(root: Path, *, base: str = "main", head: str = "HEAD") -> TechniqueResult:
    context = PluginContext(
        root=root,
        stage="phase",
        revision=_git(root, "rev-parse", "HEAD"),
        base_revision=base,
        phase_head=head,
        kind="deliver",
        domain="general",
    )
    return TrustSurfacePlugin().run(load_project_config(root), context)


def _output_list(result: TechniqueResult, key: str) -> list[str]:
    value = result.output[key]
    assert isinstance(value, list)
    assert all(isinstance(item, str) for item in value)
    return [item for item in value if isinstance(item, str)]


def test_plugin_satisfies_builtin_protocol() -> None:
    plugin = TrustSurfacePlugin()

    assert isinstance(plugin, BuiltinPlugin)
    assert plugin.plugin_id == "meta-trust-surface"


def test_trust_surface_hits_use_base_patterns_and_never_fail(repo: Path) -> None:
    (repo / "ci" / "run.sh").write_text("echo changed\n", encoding="utf-8")
    (repo / "baselines" / "snap.json").write_text("{}\n", encoding="utf-8")
    (repo / "orchestra.toml").write_text(ORCHESTRA_TOML.replace('"ci/**", ', ""), encoding="utf-8")
    (repo / "docs.md").write_text("more docs\n", encoding="utf-8")
    _commit(repo, "touch trust surface")

    result = _run(repo)

    assert result.verdict == "pass"
    assert _output_list(result, "trust_surface_hits") == [
        "baselines/snap.json",
        "ci/run.sh",
        "orchestra.toml",
    ]
    assert _output_list(result, "policy_weakenings") == []
    assert _output_list(result, "unruled_suppressions") == []
    TrustSurfacePlugin().validate_result(result)


def test_orchestra_toml_is_a_hit_even_when_base_paths_omit_it(repo: Path) -> None:
    (repo / "orchestra.toml").write_text(ORCHESTRA_TOML + "\n# edit\n", encoding="utf-8")
    _commit(repo, "edit config")

    assert _output_list(_run(repo), "trust_surface_hits") == ["orchestra.toml"]


def test_bare_noqa_in_added_line_fails(repo: Path) -> None:
    (repo / "new.py").write_text("x = 1\ny = missing  # noqa\n", encoding="utf-8")
    _commit(repo, "add bare noqa")

    result = _run(repo)

    assert result.verdict == "fail"
    assert _output_list(result, "unruled_suppressions") == ["new.py:2"]


def test_bare_pyright_ignore_in_added_line_fails(repo: Path) -> None:
    (repo / "new.py").write_text(f"y = missing  {BARE_PYRIGHT_IGNORE}\n", encoding="utf-8")
    _commit(repo, "add bare pyright ignore")

    result = _run(repo)

    assert result.verdict == "fail"
    assert _output_list(result, "unruled_suppressions") == ["new.py:1"]


def test_ruled_suppressions_with_reason_pass(repo: Path) -> None:
    (repo / "new.py").write_text(
        "y = missing  # pyright: ignore[reportUndefinedVariable]  # injected by the host\n"
        "import os  # noqa: F401\n",
        encoding="utf-8",
    )
    _commit(repo, "add ruled suppressions")

    result = _run(repo)

    assert result.verdict == "pass"
    assert _output_list(result, "unruled_suppressions") == []


def test_suppression_marker_inside_string_literal_is_not_reported(repo: Path) -> None:
    (repo / "new.py").write_text(
        f"text = \"y = missing  {NOQA}\"\nother = 'x  {BARE_PYRIGHT_IGNORE}'\n", encoding="utf-8"
    )
    _commit(repo, "add marker in string")

    result = _run(repo)

    assert result.verdict == "pass"
    assert _output_list(result, "unruled_suppressions") == []


def test_suppression_marker_inside_multiline_string_is_not_reported(repo: Path) -> None:
    (repo / "new.py").write_text(
        f'text = """\nline one  {NOQA}\nline two  {BARE_PYRIGHT_IGNORE}\n"""\n', encoding="utf-8"
    )
    _commit(repo, "add marker in multiline string")

    result = _run(repo)

    assert result.verdict == "pass"
    assert _output_list(result, "unruled_suppressions") == []


def test_comment_after_string_with_marker_is_still_reported(repo: Path) -> None:
    (repo / "new.py").write_text('text = "# noqa"  # noqa\n', encoding="utf-8")
    _commit(repo, "add real comment after string")

    result = _run(repo)

    assert result.verdict == "fail"
    assert _output_list(result, "unruled_suppressions") == ["new.py:1"]


def test_untokenizable_python_file_reports_no_suppressions(repo: Path) -> None:
    (repo / "new.py").write_text('text = """unterminated  # noqa\n', encoding="utf-8")
    _commit(repo, "add untokenizable file")

    result = _run(repo)

    assert result.verdict == "pass"
    assert _output_list(result, "unruled_suppressions") == []


def test_pre_existing_suppressions_are_not_reported(repo: Path) -> None:
    (repo / "legacy.py").write_text(OLD_DEBT + "other = 2\n", encoding="utf-8")
    _commit(repo, "touch legacy file")

    result = _run(repo)

    assert result.verdict == "pass"
    assert _output_list(result, "unruled_suppressions") == []


def test_suppression_in_non_python_file_is_ignored(repo: Path) -> None:
    (repo / "docs.md").write_text("docs\nuse # noqa sparingly\n", encoding="utf-8")
    _commit(repo, "docs mention noqa")

    assert _run(repo).verdict == "pass"


def test_weakened_type_checking_mode_fails(repo: Path) -> None:
    (repo / "pyproject.toml").write_text(
        PYPROJECT.replace('"standard"', '"basic"'), encoding="utf-8"
    )
    _commit(repo, "weaken type checking")

    result = _run(repo)

    assert result.verdict == "fail"
    assert _output_list(result, "policy_weakenings") == [
        "[tool.basedpyright].typeCheckingMode is weaker"
    ]


def test_added_ruff_ignore_and_removed_rule_fail(repo: Path) -> None:
    (repo / "pyproject.toml").write_text(
        PYPROJECT.replace('select = ["E", "F"]', 'select = ["E"]').replace(
            'ignore = ["E501"]', 'ignore = ["E501", "F401"]'
        ),
        encoding="utf-8",
    )
    _commit(repo, "weaken ruff")

    result = _run(repo)

    assert result.verdict == "fail"
    assert _output_list(result, "policy_weakenings") == [
        "[tool.ruff.lint] adds ignored rules",
        "[tool.ruff.lint] removes selected rules",
    ]


def test_stronger_policy_passes(repo: Path) -> None:
    (repo / "pyproject.toml").write_text(
        PYPROJECT.replace('"standard"', '"strict"'), encoding="utf-8"
    )
    _commit(repo, "strengthen type checking")

    assert _run(repo).verdict == "pass"


def test_unchanged_pyproject_without_python_policy_passes(tmp_path: Path) -> None:
    root = tmp_path / "plain"
    _git(tmp_path, "init", "-q", "-b", "main", str(root))
    (root / "orchestra.toml").write_text(ORCHESTRA_TOML, encoding="utf-8")
    (root / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    _commit(root, "base")
    _git(root, "checkout", "-q", "-b", "feature")
    (root / "pyproject.toml").write_text('[project]\nname = "y"\n', encoding="utf-8")
    _commit(root, "rename project")

    assert _run(root).verdict == "pass"


def test_added_nested_override_config_fails(repo: Path) -> None:
    (repo / "pkg").mkdir()
    (repo / "pkg" / "ruff.toml").write_text("line-length = 150\n", encoding="utf-8")
    _commit(repo, "add nested ruff config")

    result = _run(repo)

    assert result.verdict == "fail"
    assert _output_list(result, "policy_weakenings") == [
        "pkg/ruff.toml can override the root Python policy"
    ]


def test_added_basedpyright_baseline_fails(repo: Path) -> None:
    (repo / ".basedpyright").mkdir()
    (repo / ".basedpyright" / "baseline.json").write_text("{}\n", encoding="utf-8")
    _commit(repo, "add baseline")

    result = _run(repo)

    assert result.verdict == "fail"
    assert _output_list(result, "policy_weakenings") == [
        ".basedpyright/baseline.json is not allowed"
    ]


def test_unresolvable_base_is_an_error_with_reason(repo: Path) -> None:
    result = _run(repo, base="no-such-ref")

    assert result.verdict == "error"
    assert "no-such-ref" in str(result.output["summary"])


def test_missing_base_project_config_raises_project_config_error(tmp_path: Path) -> None:
    root = tmp_path / "bare"
    _git(tmp_path, "init", "-q", "-b", "main", str(root))
    (root / "a.py").write_text("a = 1\n", encoding="utf-8")
    _commit(root, "base")
    _git(root, "checkout", "-q", "-b", "feature")
    (root / "orchestra.toml").write_text(ORCHESTRA_TOML, encoding="utf-8")
    _commit(root, "add config")

    context = PluginContext(
        root=root,
        stage="phase",
        revision="x",
        base_revision="main",
        kind="deliver",
        domain="general",
    )
    with pytest.raises(ProjectConfigError):
        TrustSurfacePlugin().run(load_project_config(root), context)


def test_validate_result_rejects_verdict_that_hides_findings(repo: Path) -> None:
    (repo / "new.py").write_text("y = missing  # noqa\n", encoding="utf-8")
    _commit(repo, "add bare noqa")
    failing = _run(repo)

    with pytest.raises(ValueError, match="does not match"):
        TrustSurfacePlugin().validate_result(TechniqueResult(verdict="pass", output=failing.output))


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("ci/**", "ci/a/b.sh", True),
        ("**/Makefile", "Makefile", True),
        ("baselines/*.json", "baselines/x/y.json", False),
        ("orchestra.toml", "orchestra.toml", True),
        ("a?c", "abc", True),
    ],
)
def test_glob_matching_follows_trust_surface_semantics(
    pattern: str, path: str, expected: bool
) -> None:
    assert matches_any(path, [pattern]) is expected


def test_unresolvable_head_is_an_error(repo: Path) -> None:
    assert _run(repo, head="no-such-head").verdict == "error"

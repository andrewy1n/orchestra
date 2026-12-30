from __future__ import annotations

import dataclasses
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from orchestra.config.project_config import CheckSpec, ProjectConfigError, load_project_config
from orchestra.tuner.evidence import digests
from orchestra.tuner.evidence.digests import cache_key, execution_digest, reset_tool_versions

CHECK = CheckSpec(id="lint", kind="static", command="ruff check", inputs=("src/**",))


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )


def commit(root: Path) -> str:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "change")
    return "HEAD"


@pytest.fixture(autouse=True)
def fresh_versions() -> Iterator[None]:
    reset_tool_versions()
    yield
    reset_tool_versions()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q")
    (tmp_path / "src").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "src" / "a.py").write_text("a = 1\n")
    (tmp_path / "docs" / "d.md").write_text("doc\n")
    for name in ("orchestra.toml", "pyproject.toml", "uv.lock"):
        (tmp_path / name).write_text(f"{name} 1\n")
    commit(tmp_path)
    return tmp_path


def key(repo: Path, check: CheckSpec = CHECK) -> str:
    found = cache_key(repo, check, "HEAD")
    assert found is not None
    return found


def test_key_is_stable_for_an_unchanged_tree(repo: Path) -> None:
    assert key(repo) == key(repo)


def test_key_changes_with_the_check_name(repo: Path) -> None:
    assert key(repo) != key(repo, dataclasses.replace(CHECK, id="other"))


def test_key_changes_with_the_check_definition(repo: Path) -> None:
    assert key(repo) != key(repo, dataclasses.replace(CHECK, command="ruff check --fix"))


@pytest.mark.parametrize("name", ["orchestra.toml", "pyproject.toml", "uv.lock"])
def test_key_changes_with_each_policy_file(repo: Path, name: str) -> None:
    before = key(repo)
    (repo / name).write_text("changed\n")
    commit(repo)
    assert key(repo) != before


def test_key_changes_with_an_input_file(repo: Path) -> None:
    before = key(repo)
    (repo / "src" / "a.py").write_text("a = 2\n")
    commit(repo)
    assert key(repo) != before


def test_key_ignores_a_file_outside_inputs(repo: Path) -> None:
    before = key(repo)
    (repo / "docs" / "d.md").write_text("other\n")
    commit(repo)
    assert key(repo) == before


def test_key_changes_with_a_tool_version(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    check = dataclasses.replace(CHECK, tools=("fake",))
    monkeypatch.setattr(digests, "tool_version", lambda root, tool: "1.0")
    before = key(repo, check)
    monkeypatch.setattr(digests, "tool_version", lambda root, tool: "2.0")
    assert key(repo, check) != before


def test_key_is_none_when_a_tool_version_cannot_be_read(repo: Path) -> None:
    check = dataclasses.replace(CHECK, tools=("no-such-tool-for-orchestra",))
    assert cache_key(repo, check, "HEAD") is None


def test_key_changes_with_the_python_version(repo: Path) -> None:
    assert cache_key(repo, CHECK, "HEAD", python="3.12") != cache_key(
        repo, CHECK, "HEAD", python="3.13"
    )


def test_plugin_key_changes_with_the_base_commit(repo: Path) -> None:
    plugin = CheckSpec(id="meta", kind="static", plugin="meta-x", inputs=("src/**",))
    first = cache_key(repo, plugin, "HEAD", base="HEAD")
    (repo / "docs" / "d.md").write_text("other\n")
    commit(repo)
    assert cache_key(repo, plugin, "HEAD", base="HEAD") != first


def test_execution_digest_ignores_cache_fields() -> None:
    cached = dataclasses.replace(CHECK, cache=True, tools=("uv",))
    assert execution_digest(cached) == execution_digest(CHECK)


VERIFY = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

"""


def write_config(root: Path, extra: str) -> None:
    (root / "orchestra.toml").write_text(
        VERIFY + f'[checks.lint]\nkind = "static"\ncommand = "true"\n{extra}\n',
        encoding="utf-8",
    )


def test_config_parses_cache_inputs_and_tools(tmp_path: Path) -> None:
    write_config(tmp_path, 'cache = true\ninputs = ["src/**"]\ntools = ["uv"]')
    check = load_project_config(tmp_path).checks["lint"]
    assert (check.cache, check.inputs, check.tools) == (True, ("src/**",), ("uv",))


def test_config_rejects_cache_with_sarif(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(
        VERIFY + '[checks.lint]\nkind = "static"\ncommand = "x {sarif}"\n'
        "cache = true\nsarif = true\nok_exit_codes = [0]\n",
        encoding="utf-8",
    )
    with pytest.raises(ProjectConfigError, match="cache and sarif"):
        load_project_config(tmp_path)


@pytest.mark.parametrize("extra", ['cache = "yes"', 'inputs = [""]', 'tools = [" "]'])
def test_config_rejects_bad_cache_fields(tmp_path: Path, extra: str) -> None:
    write_config(tmp_path, extra)
    with pytest.raises(ProjectConfigError):
        load_project_config(tmp_path)

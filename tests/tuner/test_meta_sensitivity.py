from __future__ import annotations

import itertools
import json
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from textwrap import dedent

import pytest

from orchestra.canon.project_config import ProjectConfig
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.tools import Git
from orchestra.tools.errors import ToolError
from orchestra.tuner.meta import sensitivity
from orchestra.tuner.meta.diff import added_lines
from orchestra.tuner.meta.mutation import apply_mutation, generate_mutations
from orchestra.tuner.meta.sensitivity import (
    MAX_HUNKS,
    MAX_MUTANTS,
    MUTANT_BUDGET_SECONDS,
    SensitivityPlugin,
)
from orchestra.tuner.plugins.api import BuiltinPlugin, PluginContext
from orchestra.tuner.plugins.runner import FileRun
from orchestra.tuner.plugins.technique import TechniqueResult, validate_technique_result

RUNNER = [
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

ADD_BASE = "def add(a, b):\n    return a - b\n\n\ndef sign(n):\n    return 0\n"
ADD_HEAD = "def add(a, b):\n    return a + b\n\n\ndef sign(n):\n    return 1\n"
ADD_TESTS = "from app import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"

CHECK_BASE = 'def check(age, banned):\n    return "no"\n'
CHECK_HEAD = dedent(
    """\
    def check(age, banned):
        if banned:
            return "no"
        if age >= 18:
            return "yes"
        return "no"
    """
)
CHECK_TESTS = dedent(
    """\
    from app import check


    def test_adult():
        assert check(30, False) == "yes"


    def test_minor():
        assert check(5, False) == "no"


    def test_banned():
        assert check(30, True) == "no"
    """
)


def _git(root: Path, *args: str) -> None:
    result = Git(root).run("-c", "user.name=meta", "-c", "user.email=meta@example.com", *args)
    assert result.returncode == 0, result.stderr


def _commit(root: Path, message: str) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message)


def _write(root: Path, files: dict[str, str]) -> None:
    for name, body in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")


def _make_repo(tmp_path: Path, base: dict[str, str], head: dict[str, str]) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _write(root, {"README.md": "readme\n", **base})
    _commit(root, "base")
    _git(root, "checkout", "-q", "-b", "feature")
    _write(root, head)
    _commit(root, "feature")
    return root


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


def _context(root: Path, domain: str = "general") -> PluginContext:
    return PluginContext(
        root=root,
        stage="phase",
        revision="HEAD",
        base_revision="main",
        phase_head="HEAD",
        domain=domain,
        kind="deliver",
    )


def _run(
    root: Path,
    domain: str = "general",
    plugin: SensitivityPlugin | None = None,
    runner: list[str] | None = None,
    workers: int | None = None,
) -> TechniqueResult:
    selected = plugin or SensitivityPlugin()
    assert isinstance(selected, BuiltinPlugin)
    config = _config(runner or RUNNER)
    if workers is not None:
        config = replace(config, verify_config={"meta-sensitivity": {"workers": workers}})
    result = selected.run(config, _context(root, domain))
    return validate_technique_result(selected, result)


def _worktree_count(root: Path) -> int:
    return Git(root).run("worktree", "list", "--porcelain").stdout.count("worktree ")


def _dict(value: JsonValue | None) -> JsonObject:
    assert isinstance(value, dict)
    return value


def _list(value: JsonValue | None) -> list[JsonValue]:
    assert isinstance(value, list)
    return value


def _hunk_labels(result: TechniqueResult) -> dict[str, str]:
    labels: dict[str, str] = {}
    for entry in _dict(result.output["by_file"]).values():
        for hunk in _list(_dict(entry)["hunks"]):
            item = _dict(hunk)
            location, label = item["location"], item["label"]
            assert isinstance(location, str)
            assert isinstance(label, str)
            labels[location] = label
    return labels


def test_hunk_a_test_catches_is_noticed_and_one_it_misses_is_not_noticed(tmp_path: Path) -> None:
    root = _make_repo(
        tmp_path,
        {"app.py": ADD_BASE},
        {"app.py": ADD_HEAD, "tests/test_app.py": ADD_TESTS},
    )
    result = _run(root)
    assert _hunk_labels(result) == {"app.py:2": "noticed", "app.py:6": "not_noticed"}
    assert result.verdict == "fail"
    assert result.output["not_noticed"] == ["app.py:6"]
    assert result.output["mutation"] == {"enabled": False}


def test_all_hunks_noticed_passes(tmp_path: Path) -> None:
    root = _make_repo(
        tmp_path,
        {"app.py": "def add(a, b):\n    return a - b\n"},
        {"app.py": "def add(a, b):\n    return a + b\n", "tests/test_app.py": ADD_TESTS},
    )
    result = _run(root)
    assert result.verdict == "pass"
    assert _hunk_labels(result) == {"app.py:2": "noticed"}


def test_hunk_that_breaks_import_is_inconclusive(tmp_path: Path) -> None:
    root = _make_repo(
        tmp_path,
        {"app.py": "def double(x):\n    return x * 2\n"},
        {
            "app.py": "from helper import twice\n\n\ndef double(x):\n    return twice(x)\n",
            "helper.py": "def twice(x):\n    return x * 2\n",
            "tests/test_app.py": "from app import double\nfrom helper import twice\n\n\n"
            "def test_double():\n    assert double(2) == twice(2)\n",
        },
    )
    result = _run(root)
    assert _hunk_labels(result) == {
        "app.py:5": "not_noticed",
        "helper.py:1-2": "inconclusive",
    }
    helper = _list(_dict(_dict(result.output["by_file"])["helper.py"])["hunks"])
    assert _dict(helper[0])["reason"] == "import, collection or setup error"


def test_runner_timeout_makes_hunks_inconclusive(tmp_path: Path) -> None:
    root = _make_repo(
        tmp_path,
        {"app.py": ADD_BASE},
        {"app.py": ADD_HEAD, "tests/test_app.py": ADD_TESTS},
    )
    sleeper = [sys.executable, "-c", "import time; time.sleep(30)", "{tests}", "{report}"]
    plugin = SensitivityPlugin(test_timeout=1.0, baseline_timeout=1.0)
    result = _run(root, plugin=plugin, runner=sleeper)
    assert set(_hunk_labels(result).values()) == {"inconclusive"}
    assert result.verdict == "pass"
    hunk = _list(_dict(_dict(result.output["by_file"])["app.py"])["hunks"])[0]
    assert "baseline run: timeout" in str(_dict(hunk)["reason"])
    assert "1 test files" in str(_dict(hunk)["reason"])


def test_baseline_timeout_is_longer_than_the_per_hunk_timeout() -> None:
    assert sensitivity.BASELINE_TIMEOUT_SECONDS > sensitivity.TEST_TIMEOUT_SECONDS
    definition = SensitivityPlugin().execution_definition(_config(RUNNER))
    assert definition["baseline_timeout_seconds"] == sensitivity.BASELINE_TIMEOUT_SECONDS


def test_only_tests_that_reference_the_changed_module_are_selected(tmp_path: Path) -> None:
    root = _make_repo(
        tmp_path,
        {
            "pkg/app.py": ADD_BASE,
            "pkg/other.py": "VALUE = 1\n",
            "tests/pkg/test_other.py": "def test_other():\n    assert False\n",
        },
        {
            "pkg/app.py": ADD_HEAD,
            "tests/pkg/test_app.py": "from pkg.app import add\n\n\n"
            "def test_add():\n    assert add(1, 2) == 3\n",
        },
    )
    result = _run(root)
    assert result.output["test_selection"] == {"pkg/app.py": {"selected": 1, "dropped": 0}}
    assert set(_hunk_labels(result).values()) <= {"noticed", "not_noticed"}


def test_comment_docstring_import_and_annotation_hunks_are_skipped(tmp_path: Path) -> None:
    base = "import os\n\n\n" + "".join(
        f"def {name}(x):\n    return x\n\n\n" for name in ("first", "second", "third")
    )
    head = (
        "import os\nimport sys\n\n\n"
        "def first(x):  # identity\n    return x\n\n\n"
        'def second(x):\n    """Return x."""\n    return x\n\n\n'
        "def third(x: int) -> int:\n    return x\n\n\n"
    )
    root = _make_repo(
        tmp_path,
        {"app.py": base},
        {"app.py": head, "tests/test_app.py": "def test_ok():\n    assert True\n"},
    )
    result = _run(root)
    assert result.verdict == "pass"
    assert result.output["skipped_hunks"] == {
        "comment": 1,
        "docstring": 1,
        "import": 1,
        "annotation": 1,
    }
    assert result.output["summary"] == "no source hunks to revert"
    assert result.output["by_file"] == {}


def test_control_flow_hunks_run_first_when_the_cap_applies(tmp_path: Path) -> None:
    base = "LIMIT = 5\n\n\ndef add(a, b):\n    return a - b\n"
    head = "LIMIT = 10\n\n\ndef add(a, b):\n    return a + b\n"
    root = _make_repo(
        tmp_path,
        {"app.py": base},
        {"app.py": head, "tests/test_app.py": ADD_TESTS},
    )
    result = _run(root, plugin=SensitivityPlugin(max_hunks=1))
    assert _hunk_labels(result) == {"app.py:5": "noticed"}
    assert result.output["hunks_total"] == 2
    assert result.output["hunks_examined"] == 1
    assert result.output["hunks_capped"] is True
    assert "1 hunks over the cap" in str(result.output["summary"])


def test_default_caps_match_the_contract() -> None:
    definition = SensitivityPlugin().execution_definition(_config(RUNNER))
    assert (MAX_HUNKS, MAX_MUTANTS, MUTANT_BUDGET_SECONDS) == (15, 20, 90.0)
    assert definition["max_hunks"] == 15
    assert definition["max_mutants"] == 20
    assert definition["budget_seconds"] == 90.0
    assert definition["workers"] == sensitivity.MAX_WORKERS


def test_refactor_domain_skips_without_creating_a_worktree(tmp_path: Path) -> None:
    root = _make_repo(
        tmp_path,
        {"app.py": ADD_BASE},
        {"app.py": ADD_HEAD, "tests/test_app.py": ADD_TESTS},
    )
    result = _run(root, domain="refactor")
    assert result.verdict == "skip"
    assert "refactor" in str(result.output["summary"])
    assert result.output["by_file"] == {}
    assert _worktree_count(root) == 1


def test_diff_without_source_hunks_passes(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, {"notes.md": "a\n"}, {"notes.md": "b\n"})
    result = _run(root, domain="guard-security")
    assert result.verdict == "pass"
    assert result.output["summary"] == "no source hunks to revert"


def test_source_change_without_any_tests_skips(tmp_path: Path) -> None:
    root = _make_repo(tmp_path, {"app.py": ADD_BASE}, {"app.py": ADD_HEAD})
    result = _run(root)
    assert result.verdict == "skip"
    assert result.output["summary"] == "no tests found for the changed surface"


def test_mutation_is_off_outside_guard_security_and_api_data(tmp_path: Path) -> None:
    root = _make_repo(
        tmp_path,
        {"app.py": CHECK_BASE},
        {"app.py": CHECK_HEAD, "tests/test_app.py": CHECK_TESTS},
    )
    result = _run(root, domain="general")
    assert result.output["mutation"] == {"enabled": False}
    assert result.output["survivors"] == []


@pytest.mark.parametrize("domain", ["guard-security", "api-data"])
def test_surviving_boundary_mutant_is_reported_with_location_and_change(
    tmp_path: Path, domain: str
) -> None:
    root = _make_repo(
        tmp_path,
        {"app.py": CHECK_BASE},
        {"app.py": CHECK_HEAD, "tests/test_app.py": CHECK_TESTS},
    )
    result = _run(root, domain=domain)
    assert result.verdict == "fail"
    assert result.output["survivors"] == ["app.py:4 >= -> >"]
    mutation = _dict(result.output["mutation"])
    assert mutation["enabled"] is True
    assert mutation["coverage"] == "measured"
    assert mutation["candidates"] == 3
    entry = _dict(_dict(result.output["by_file"])["app.py"])
    statuses = sorted(str(_dict(item)["status"]) for item in _list(entry["mutants"]))
    assert statuses == ["killed", "killed", "survived"]
    assert entry["survivors"] == ["app.py:4 >= -> >"]


def test_mutant_cap_limits_the_mutants_run(tmp_path: Path) -> None:
    root = _make_repo(
        tmp_path,
        {"app.py": CHECK_BASE},
        {"app.py": CHECK_HEAD, "tests/test_app.py": CHECK_TESTS},
    )
    result = _run(root, domain="guard-security", plugin=SensitivityPlugin(max_mutants=1))
    mutation = _dict(result.output["mutation"])
    assert (mutation["candidates"], mutation["planned"], mutation["run"]) == (3, 1, 1)
    assert mutation["capped"] is True
    assert mutation["budget_exhausted"] is False


def test_mutation_budget_stops_cleanly_and_says_so(tmp_path: Path) -> None:
    root = _make_repo(
        tmp_path,
        {"app.py": CHECK_BASE},
        {"app.py": CHECK_HEAD, "tests/test_app.py": CHECK_TESTS},
    )
    ticks = itertools.count(0, 60)
    plugin = SensitivityPlugin(clock=lambda: float(next(ticks)))
    result = _run(root, domain="guard-security", plugin=plugin)
    mutation = _dict(result.output["mutation"])
    assert mutation["run"] == 1
    assert mutation["budget_exhausted"] is True
    assert "mutation budget of 90s exhausted after 1 of 3 mutants" in str(result.output["summary"])
    assert _worktree_count(root) == 1


def test_total_budget_is_shared_by_every_phase_of_the_run(tmp_path: Path) -> None:
    root = _make_repo(
        tmp_path,
        {"app.py": CHECK_BASE},
        {"app.py": CHECK_HEAD, "tests/test_app.py": CHECK_TESTS},
    )
    result = _run(root, domain="guard-security", plugin=SensitivityPlugin(total_seconds=0.0))
    assert not result.output["survivors"]
    assert not result.output["not_noticed"]
    assert "overall time budget exhausted" in json.dumps(result.output)
    assert _worktree_count(root) == 1


def test_survivors_are_grouped_by_file_and_rendered_capped_at_ten(tmp_path: Path) -> None:
    def module(name: str) -> str:
        return "".join(f"def {name}{index}(x):\n    return x < 1\n\n\n" for index in range(6))

    tests = "import a\nimport b\n\n\ndef test_calls_only():\n" + "".join(
        f"    {name}.{name}{index}(0)\n" for name in "ab" for index in range(6)
    )
    root = _make_repo(
        tmp_path,
        {"keep.txt": "x\n"},
        {"a.py": module("a"), "b.py": module("b"), "tests/test_calls.py": tests},
    )
    result = _run(root, domain="api-data")
    survivors = _list(result.output["survivors"])
    assert len(survivors) == 12
    assert [str(item).split(":")[0] for item in survivors] == ["a.py"] * 6 + ["b.py"] * 6
    by_file = _dict(result.output["by_file"])
    assert [len(_list(_dict(by_file[name])["survivors"])) for name in ("a.py", "b.py")] == [6, 6]
    rendered = str(result.output["rendered"])
    assert "survivors (12):" in rendered
    assert sum(1 for line in rendered.splitlines() if line.startswith(("- a.py", "- b.py"))) == 10
    assert "- ... 2 more in the check-run body" in rendered


def test_worktree_is_removed_when_the_runner_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_repo(
        tmp_path,
        {"app.py": ADD_BASE},
        {"app.py": ADD_HEAD, "tests/test_app.py": ADD_TESTS},
    )
    seen: list[Path] = []

    def boom(
        tree: Path | str,
        test_file: str,
        runner: object,
        timeout: float | None = None,
        *,
        env: object = None,
    ) -> object:
        del test_file, runner, timeout, env
        seen.append(Path(tree))
        raise ToolError("runner exploded", ["pytest"], None, "")

    monkeypatch.setattr(sensitivity, "run_file_cases", boom)
    with pytest.raises(ToolError, match="runner exploded"):
        _run(root)
    assert len(seen) == 1
    assert not seen[0].exists()
    assert _worktree_count(root) == 1


def test_worktree_is_removed_after_a_normal_run(tmp_path: Path) -> None:
    root = _make_repo(
        tmp_path,
        {"app.py": ADD_BASE},
        {"app.py": ADD_HEAD, "tests/test_app.py": ADD_TESTS},
    )
    _run(root, domain="guard-security")
    assert _worktree_count(root) == 1


MUTATION_SOURCE = dedent(
    """\
    def f(a, b, flag, items):
        if a < b and flag:
            return not flag
        if a >= b or a == b:
            return True
        if a != b:
            return False
        for item in items:
            if item > a:
                return item
            if item <= a:
                return 0
        return None
    """
).encode()


def _mutants(source: bytes) -> dict[str, str]:
    lines = frozenset(range(1, 20))
    return {
        item.describe(): apply_mutation(source, item).decode()
        for item in generate_mutations("m.py", source, lines)
    }


def test_operator_table_flips_comparisons_booleans_and_drops_not() -> None:
    found = _mutants(MUTATION_SOURCE)
    assert {
        "m.py:2 < -> <=",
        "m.py:2 and -> or",
        "m.py:3 not flag -> flag",
        "m.py:4 >= -> >",
        "m.py:4 or -> and",
        "m.py:4 == -> !=",
        "m.py:5 True -> False",
        "m.py:6 != -> ==",
        "m.py:7 False -> True",
        "m.py:9 > -> >=",
        "m.py:11 <= -> <",
    } <= set(found)
    assert "if a <= b and flag:" in found["m.py:2 < -> <="]
    assert "return flag" in found["m.py:3 not flag -> flag"]


def test_guard_removal_replaces_an_if_that_only_exits_with_pass() -> None:
    found = _mutants(MUTATION_SOURCE)
    guard = found["m.py:6 if a != b: -> pass"]
    assert "    pass\n    for item in items:" in guard
    assert "return False" not in guard


def test_early_return_removal_applies_to_returns_inside_compound_statements() -> None:
    source = b"def f(x):\n    for i in x:\n        print(i)\n        return i\n    return 0\n"
    found = _mutants(source)
    assert "m.py:4 return i -> pass" in found
    assert not any(key.startswith("m.py:5") for key in found)


def test_mutations_only_touch_requested_lines() -> None:
    source = b"def f(a, b):\n    x = a < b\n    y = a > b\n    return x, y\n"
    mutations = generate_mutations("m.py", source, frozenset({3}))
    assert [item.describe() for item in mutations] == ["m.py:3 > -> >="]


BROKEN_RUNNER = [sys.executable, "-c", "raise SystemExit(3)", "{tests}", "{report}"]


def test_meta_runner_replaces_the_unit_runner_when_reverting_hunks(tmp_path: Path) -> None:
    root = _make_repo(
        tmp_path,
        {"app.py": ADD_BASE},
        {"app.py": ADD_HEAD, "tests/test_app.py": ADD_TESTS},
    )
    config = replace(_config(BROKEN_RUNNER), verify_config={"meta": {"runner": RUNNER}})
    plugin = SensitivityPlugin()
    result = validate_technique_result(plugin, plugin.run(config, _context(root)))
    assert _hunk_labels(result) == {"app.py:2": "noticed", "app.py:6": "not_noticed"}


def test_unit_runner_is_used_without_a_meta_runner(tmp_path: Path) -> None:
    root = _make_repo(
        tmp_path,
        {"app.py": ADD_BASE},
        {"app.py": ADD_HEAD, "tests/test_app.py": ADD_TESTS},
    )
    result = _run(root, runner=BROKEN_RUNNER)
    assert set(_hunk_labels(result).values()) == {"inconclusive"}


def test_execution_definition_follows_the_meta_runner() -> None:
    plugin = SensitivityPlugin()
    unit = _config(BROKEN_RUNNER)
    meta = replace(unit, verify_config={"meta": {"runner": RUNNER}})
    assert plugin.execution_definition(meta)["runner_argv"] == RUNNER
    assert plugin.execution_definition(meta) != plugin.execution_definition(unit)


def test_validate_config_rejects_an_invalid_meta_runner() -> None:
    config = replace(_config(RUNNER), verify_config={"meta": {"runner": ["pytest"]}})
    with pytest.raises(ValueError, match=r"verify\.meta"):
        SensitivityPlugin().validate_config(config)


_PARALLEL_BASE = dedent(
    """\
    def keep(a, b):
        return a > b


    def limit(n):
        return n < 1


    def extra():
        return 0
    """
)
_PARALLEL_HEAD = dedent(
    """\
    def keep(a, b):
        return a > b


    def limit(n):
        return n <= 1


    def extra():
        return 1
    """
)


def _module_tests(module: str) -> str:
    return dedent(
        f"""\
        from {module} import limit


        def test_limit():
            assert limit(1) is True
            assert limit(2) is False
        """
    )


def _parallel_repo(tmp_path: Path) -> Path:
    return _make_repo(
        tmp_path,
        {"a.py": _PARALLEL_BASE, "b.py": _PARALLEL_BASE},
        {
            "a.py": _PARALLEL_HEAD,
            "b.py": _PARALLEL_HEAD,
            "tests/test_a.py": _module_tests("a"),
            "tests/test_b.py": _module_tests("b"),
        },
    )


def _diff_lines(before: str, after: str) -> set[int]:
    left = before.splitlines()
    right = after.splitlines()
    found = {
        number
        for number, (one, two) in enumerate(zip(left, right, strict=False), start=1)
        if one != two
    }
    if len(left) != len(right):
        found.update(range(min(len(left), len(right)) + 1, max(len(left), len(right)) + 1))
    return found


def _overlaps(intervals: Sequence[tuple[float, float]]) -> bool:
    ordered = sorted(intervals)
    return any(right > start for (_, right), (start, _) in itertools.pairwise(ordered))


def test_workers_one_keeps_the_budget_limits() -> None:
    config = replace(_config(RUNNER), verify_config={"meta-sensitivity": {"workers": 1}})
    definition = SensitivityPlugin().execution_definition(config)
    assert definition["workers"] == 1
    assert definition["max_hunks"] == MAX_HUNKS
    assert definition["max_mutants"] == MAX_MUTANTS
    assert definition["budget_seconds"] == MUTANT_BUDGET_SECONDS
    assert definition["total_budget_seconds"] == sensitivity.TOTAL_BUDGET_SECONDS
    assert definition["baseline_timeout_seconds"] == sensitivity.BASELINE_TIMEOUT_SECONDS
    assert definition["test_timeout_seconds"] == sensitivity.TEST_TIMEOUT_SECONDS


@pytest.mark.parametrize("workers", [0, 5, True, "4"])
def test_workers_must_be_an_integer_from_one_to_four(workers: JsonValue) -> None:
    config = replace(_config(RUNNER), verify_config={"meta-sensitivity": {"workers": workers}})
    plugin = SensitivityPlugin()
    with pytest.raises(ValueError, match=r"\[verify\.meta-sensitivity\]\.workers"):
        plugin.validate_config(config)
    with pytest.raises(ValueError, match=r"\[verify\.meta-sensitivity\]\.workers"):
        plugin.execution_definition(config)


def test_parallel_and_serial_runs_give_the_same_verdict_and_sorted_output(tmp_path: Path) -> None:
    root = _parallel_repo(tmp_path)
    serial = _run(root, domain="guard-security", workers=1)
    parallel = _run(root, domain="guard-security", workers=sensitivity.MAX_WORKERS)
    assert serial.verdict == parallel.verdict == "fail"
    assert serial.output == parallel.output
    assert serial.output["not_noticed"]
    mutation = _dict(serial.output["mutation"])
    assert mutation["enabled"] is True
    run_count = mutation["run"]
    assert isinstance(run_count, int)
    assert run_count >= 1
    assert _worktree_count(root) == 1


def test_mutants_touch_only_changed_lines_and_each_worker_has_its_own_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _parallel_repo(tmp_path)
    changed = {
        name: {line.line for line in added_lines(root, "main", "HEAD", [name])}
        for name in ("a.py", "b.py")
    }
    keep_line = next(
        number for number, line in enumerate(_PARALLEL_HEAD.splitlines(), start=1) if ">" in line
    )
    assert keep_line not in changed["a.py"]
    assert keep_line not in changed["b.py"]
    head_text = {name: (root / name).read_text(encoding="utf-8") for name in changed}
    by_thread: dict[int, set[Path]] = {}
    homes: dict[int, set[Path]] = {}
    recorded = threading.Lock()
    gate = threading.Barrier(2)
    opened = threading.Event()
    real = sensitivity.run_file_cases

    def spy(
        tree: Path | str,
        test_file: str,
        runner: Sequence[str],
        timeout: float | None = None,
        *,
        env: Mapping[str, str] | None = None,
    ) -> FileRun:
        ident = threading.get_ident()
        workspace = Path(tree).resolve()
        assert env is not None
        home = Path(env["HOME"]).resolve()
        assert home.is_dir()
        assert home != workspace
        assert home != Path.home()
        with recorded:
            by_thread.setdefault(ident, set()).add(workspace)
            homes.setdefault(ident, set()).add(home)
        for name, original in head_text.items():
            current = (workspace / name).read_text(encoding="utf-8")
            if current != original:
                assert _diff_lines(original, current) <= changed[name]
        if not opened.is_set():
            try:
                gate.wait(timeout=10)
            except threading.BrokenBarrierError as exc:
                raise AssertionError("sensitivity cases did not run on two workers") from exc
            opened.set()
        return real(tree, test_file, runner, timeout, env=env)

    monkeypatch.setattr(sensitivity, "run_file_cases", spy)
    result = _run(root, domain="guard-security", workers=2)
    mutant_lines: list[tuple[str, int]] = []
    for name, entry in _dict(result.output["by_file"]).items():
        for mutant in _list(_dict(entry)["mutants"]):
            item = _dict(mutant)
            location = item["location"]
            assert isinstance(location, str)
            path, line_text = location.split(":")
            assert path == name
            line = int(line_text)
            assert line in changed[path]
            assert line != keep_line
            mutant_lines.append((path, line))
    assert mutant_lines
    assert all(len(paths) == 1 for paths in by_thread.values())
    assert all(len(paths) == 1 for paths in homes.values())
    trees = {next(iter(paths)) for paths in by_thread.values()}
    home_paths = {next(iter(paths)) for paths in homes.values()}
    assert len(trees) >= 2
    assert len(home_paths) >= 2
    assert trees.isdisjoint(home_paths)
    assert all(tree != root.resolve() for tree in trees)
    assert _worktree_count(root) == 1


def test_parallel_cases_overlap_while_one_worker_runs_them_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base: dict[str, str] = {}
    head: dict[str, str] = {}
    for index in range(4):
        base[f"m{index}.py"] = "def value():\n    return 0\n"
        head[f"m{index}.py"] = "def value():\n    return 1\n"
        head[f"tests/test_m{index}.py"] = (
            f"from m{index} import value\n\n\ndef test_value():\n    assert value() == 1\n"
        )
    root = _make_repo(tmp_path, base, head)
    delay = 0.2

    def time_cases(workers: int) -> list[tuple[int, Path, float, float]]:
        records: list[tuple[int, Path, float, float]] = []
        guard = threading.Lock()

        def slow(
            tree: Path | str,
            test_file: str,
            runner: Sequence[str],
            timeout: float | None = None,
            *,
            env: Mapping[str, str] | None = None,
        ) -> FileRun:
            del test_file, runner, timeout, env
            start = time.monotonic()
            time.sleep(delay)
            end = time.monotonic()
            with guard:
                records.append((threading.get_ident(), Path(tree).resolve(), start, end))
            return FileRun(outcomes={"case": "passed"}, report_written=True, timed_out=False)

        monkeypatch.setattr(sensitivity, "run_file_cases", slow)
        _run(root, workers=workers)
        return records

    parallel = time_cases(sensitivity.MAX_WORKERS)
    serial = time_cases(1)
    parallel_intervals = [(start, end) for _, _, start, end in parallel]
    serial_intervals = [(start, end) for _, _, start, end in serial]
    assert len(parallel) >= 4
    assert _overlaps(parallel_intervals)
    assert not _overlaps(serial_intervals)
    span = max(end for _, end in parallel_intervals) - min(start for start, _ in parallel_intervals)
    duration = sum(end - start for start, end in parallel_intervals)
    assert span < duration
    by_thread: dict[int, set[Path]] = {}
    for ident, path, _, _ in parallel:
        by_thread.setdefault(ident, set()).add(path)
    owners: dict[Path, int] = {}
    for ident, paths in by_thread.items():
        assert len(paths) == 1
        path = next(iter(paths))
        assert owners.get(path, ident) == ident
        owners[path] = ident
    assert len(owners) >= 2
    assert len({path for _, path, _, _ in serial}) == 1
    assert _worktree_count(root) == 1

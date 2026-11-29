from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "check_semgrep_baseline.py"
_REAL_BASELINE = ".semgrep/assertions-baseline.json"


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_semgrep_baseline", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _finding(path: str, rule: str) -> dict[str, object]:
    return {"check_id": rule, "path": path, "start": {"line": 1}}


def _semgrep_json(*findings: dict[str, object]) -> str:
    return json.dumps({"results": list(findings), "errors": []})


def _write_baseline(tmp_path: Path, entries: dict[str, int]) -> Path:
    path = tmp_path / "baseline.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def _run(tmp_path: Path, baseline: Path, output: str) -> int:
    return _script().main(
        ["--root", str(tmp_path), "--baseline", str(baseline)],
        runner=lambda root: output,
    )


def test_group_counts_findings_by_path_and_rule() -> None:
    raw = _semgrep_json(
        _finding("tests/a.py", "rule-x"),
        _finding("tests/a.py", "rule-x"),
        _finding("tests/b.py", "rule-x"),
    )
    assert _script().group(raw) == {"tests/a.py::rule-x": 2, "tests/b.py::rule-x": 1}


def test_matching_baseline_passes(tmp_path: Path) -> None:
    baseline = _write_baseline(tmp_path, {"tests/a.py::rule-x": 2})
    raw = _semgrep_json(_finding("tests/a.py", "rule-x"), _finding("tests/a.py", "rule-x"))
    assert _run(tmp_path, baseline, raw) == 0


def test_matching_baseline_passes_compare() -> None:
    findings = [_finding("tests/a.py", "rule-x")]
    assert _script().compare(findings, {"tests/a.py::rule-x": 1}) == []


def test_shrunk_findings_with_matching_entries_pass_compare() -> None:
    assert _script().compare([], {}) == []


def test_new_finding_fails(tmp_path: Path) -> None:
    baseline = _write_baseline(tmp_path, {"tests/a.py::rule-x": 1})
    raw = _semgrep_json(_finding("tests/a.py", "rule-x"), _finding("tests/b.py", "rule-y"))
    assert _run(tmp_path, baseline, raw) == 1


def test_new_finding_fails_compare_names_the_pair() -> None:
    problems = _script().compare([_finding("tests/b.py", "rule-y")], {})
    assert len(problems) == 1
    assert "tests/b.py::rule-y" in problems[0]


def test_grown_count_fails(tmp_path: Path) -> None:
    baseline = _write_baseline(tmp_path, {"tests/a.py::rule-x": 1})
    raw = _semgrep_json(_finding("tests/a.py", "rule-x"), _finding("tests/a.py", "rule-x"))
    assert _run(tmp_path, baseline, raw) == 1


def test_grown_count_fails_compare_names_the_pair() -> None:
    findings = [_finding("tests/a.py", "rule-x")] * 3
    problems = _script().compare(findings, {"tests/a.py::rule-x": 2})
    assert len(problems) == 1
    assert "tests/a.py::rule-x" in problems[0]


def test_stale_entry_fails_when_no_finding(tmp_path: Path) -> None:
    baseline = _write_baseline(tmp_path, {"tests/gone.py::rule-x": 1})
    assert _run(tmp_path, baseline, _semgrep_json()) == 1


def test_stale_entry_fails_when_count_larger_than_found(tmp_path: Path) -> None:
    baseline = _write_baseline(tmp_path, {"tests/a.py::rule-x": 3})
    raw = _semgrep_json(_finding("tests/a.py", "rule-x"))
    assert _run(tmp_path, baseline, raw) == 1


def test_stale_entry_fails_compare_names_the_pair() -> None:
    problems = _script().compare([], {"tests/gone.py::rule-x": 1})
    assert len(problems) == 1
    assert "tests/gone.py::rule-x" in problems[0]


def test_missing_baseline_fails(tmp_path: Path) -> None:
    code = _run(tmp_path, tmp_path / "absent.json", _semgrep_json())
    assert code == 1


def test_missing_baseline_fails_load(tmp_path: Path) -> None:
    script = _script()
    load = script.load_baseline
    with pytest.raises(script.BaselineError):
        load(tmp_path / "absent.json")


def test_invalid_baseline_fails_load(tmp_path: Path) -> None:
    path = tmp_path / "baseline.json"
    path.write_text("not json", encoding="utf-8")
    script = _script()
    load = script.load_baseline
    with pytest.raises(script.BaselineError):
        load(path)


def test_load_baseline_reads_counts(tmp_path: Path) -> None:
    path = _write_baseline(tmp_path, {"tests/a.py::rule-x": 2})
    assert _script().load_baseline(path) == {"tests/a.py::rule-x": 2}


def test_semgrep_failure_fails_when_runner_raises(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    baseline = _write_baseline(tmp_path, {})

    def runner(root: Path) -> str:
        raise RuntimeError("semgrep exploded")

    code = _script().main(["--root", str(tmp_path), "--baseline", str(baseline)], runner=runner)
    assert code == 1
    assert "semgrep exploded" in capsys.readouterr().err


def test_semgrep_failure_fails_on_non_json_output(tmp_path: Path) -> None:
    baseline = _write_baseline(tmp_path, {})
    assert _run(tmp_path, baseline, "Traceback: not json") == 1


def test_semgrep_failure_fails_on_json_with_errors(tmp_path: Path) -> None:
    baseline = _write_baseline(tmp_path, {})
    raw = json.dumps({"results": [], "errors": [{"message": "rule parse error"}]})
    assert _run(tmp_path, baseline, raw) == 1


def test_script_passes_on_tree() -> None:
    code = _script().main(["--root", str(_ROOT), "--baseline", str(_ROOT / _REAL_BASELINE)])
    assert code == 0

import ast
import re
import warnings
from pathlib import Path

import pytest

from tests.guard_scan import GuardScanError, load_entries
from tests.payload_reads_support import (
    count_reads,
    direct_reads,
    load_baseline,
    ratchet_failures,
    ratchet_notes,
)


def reads_in(source: str) -> int:
    return direct_reads(ast.parse(source))


def write_module(root: Path, relative: str, source: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")


def test_record_payload_call_is_a_direct_read() -> None:
    assert reads_in("x = record_payload(record)\n") == 1
    assert reads_in("x = views.record_payload(record)\n") == 1


def test_payload_key_subscript_is_a_direct_read() -> None:
    assert reads_in('x = record["payload"]\n') == 1


def test_payload_get_call_is_a_direct_read() -> None:
    assert reads_in('x = record.get("payload")\n') == 1


def test_get_on_payload_named_receiver_is_a_direct_read() -> None:
    assert reads_in('x = payload.get("a")\n') == 1
    assert reads_in('x = payload["a"]\n') == 1
    assert reads_in('x = record.payload.get("a")\n') == 2
    assert reads_in('x = row_payload["a"]\n') == 1
    assert reads_in('x = self.event_payload.get("a")\n') == 1


def test_get_on_record_payload_result_is_a_direct_read() -> None:
    assert reads_in('x = record_payload(r).get("x")\n') == 2
    assert reads_in('x = record_payload(r)["x"]\n') == 2


def test_payload_write_is_not_a_direct_read() -> None:
    assert reads_in('payload["k"] = v\n') == 0
    assert reads_in('record.payload["k"] = v\n') == 1


def test_payload_attribute_load_is_a_direct_read() -> None:
    assert reads_in("x = record.payload\n") == 1


def test_chained_subscript_counts_each_read() -> None:
    assert reads_in('x = record["payload"]["x"]\n') == 2
    assert reads_in('x = record_payload(r)["x"]\n') == 2
    assert reads_in('x = record.payload["x"]\n') == 2


def test_chained_get_counts_each_read() -> None:
    assert reads_in('x = record.get("payload").get("x")\n') == 2
    assert reads_in('x = record.payload.get("x")\n') == 2


def test_augmented_assignment_on_payload_is_a_direct_read() -> None:
    assert reads_in('payload["k"] += 1\n') == 1
    assert reads_in('payload["k"] = 1\n') == 0


def test_aliasing_a_payload_attribute_still_counts() -> None:
    assert reads_in('body = record.payload\nbody["x"]\nbody.get("y")\n') == 1


def test_private_helper_call_is_not_a_direct_read() -> None:
    assert reads_in("x = _text(record)\n") == 0
    assert reads_in('x = other.get("a")\n') == 0


def test_reader_module_read_is_not_counted(tmp_path: Path) -> None:
    write_module(tmp_path, "orchestra/reader.py", "x = record_payload(r)\n")
    write_module(tmp_path, "orchestra/sub/user.py", 'x = payload["a"]\ny = record_payload(r)\n')
    write_module(tmp_path, "orchestra/clean.py", "x = _text(r)\n")
    counts = count_reads(tmp_path, {"orchestra/reader.py"})
    assert counts == {"orchestra/sub/user.py": 2}


def test_unparsable_file_fails_the_scan(tmp_path: Path) -> None:
    write_module(tmp_path, "orchestra/broken.py", "def (:\n")
    with pytest.raises(GuardScanError, match=r"orchestra/broken\.py"):
        count_reads(tmp_path, set())


def test_file_above_baseline_fails() -> None:
    assert ratchet_failures({"src/a.py": 3}, {"src/a.py": 2}) == [
        "src/a.py has 3 direct payload reads, baseline 2"
    ]


def test_new_file_with_reads_fails() -> None:
    assert ratchet_failures({"src/new.py": 1}, {}) == [
        "src/new.py has 1 direct payload reads, baseline 0"
    ]


def test_file_below_baseline_passes() -> None:
    assert ratchet_failures({"src/a.py": 1}, {"src/a.py": 4}) == []


def test_stale_baseline_entry_passes() -> None:
    assert ratchet_failures({}, {"src/gone.py": 2}) == []


def test_below_baseline_note_says_lower_the_baseline() -> None:
    assert ratchet_notes({"src/a.py": 1}, {"src/a.py": 4}) == [
        "src/a.py has 1 direct payload reads, baseline 4: lower the baseline to 1"
    ]


def test_stale_baseline_note_says_remove_it() -> None:
    assert ratchet_notes({}, {"src/gone.py": 2}) == ["stale baseline entry src/gone.py: remove it"]


def test_matching_counts_pass() -> None:
    assert ratchet_failures({"src/a.py": 2, "src/b.py": 5}, {"src/a.py": 2, "src/b.py": 5}) == []


def test_missing_baseline_file_fails(tmp_path: Path) -> None:
    with pytest.raises(GuardScanError, match=r"baseline.json"):
        load_baseline(tmp_path / "baseline.json")


@pytest.mark.parametrize(
    "text",
    ["{not json", '["src/a.py"]', '{"src/a.py": "2"}', '{"src/a.py": 0}', '{"src/a.py": true}'],
    ids=["invalid-json", "list", "string-count", "zero-count", "true-count"],
)
def test_malformed_baseline_fails(tmp_path: Path, text: str) -> None:
    path = tmp_path / "baseline.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(GuardScanError, match=r"baseline.json"):
        load_baseline(path)


def test_valid_baseline_loads(tmp_path: Path) -> None:
    path = tmp_path / "baseline.json"
    path.write_text('{"src/a.py": 2}', encoding="utf-8")
    assert load_baseline(path) == {"src/a.py": 2}


REPO_ROOT = Path(__file__).resolve().parents[1]
BASELINE = REPO_ROOT / "tests" / "payload_read_baseline.json"
READERS = REPO_ROOT / "tests" / "payload_readers.txt"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"


def test_committed_baseline_lists_each_file_count() -> None:
    baseline = load_baseline(BASELINE)
    assert baseline
    for relative in baseline:
        assert (REPO_ROOT / relative).is_file(), relative


def test_reader_list_is_declared_and_each_entry_exists() -> None:
    readers = load_entries(READERS)
    assert readers
    assert readers == sorted(set(readers))
    for relative in readers:
        assert relative.startswith("orchestra/") and relative.endswith(".py"), relative
        assert (REPO_ROOT / relative).is_file(), relative


def test_real_tree_passes_committed_baseline() -> None:
    counts = count_reads(REPO_ROOT, load_entries(READERS))
    baseline = load_baseline(BASELINE)
    for note in ratchet_notes(counts, baseline):
        warnings.warn(note, stacklevel=1)
    assert ratchet_failures(counts, baseline) == []


def test_guard_runs_in_the_ci_test_job() -> None:
    assert Path(__file__).parent == REPO_ROOT / "tests"
    runs = re.findall(r"run: (uv run pytest .*)", CI_WORKFLOW.read_text(encoding="utf-8"))
    broad = [run for run in runs if re.search(r"\btests(\s|$)", run)]
    assert len(broad) == 1
    assert re.findall(r"--ignore=(\S+)", broad[0]) == ["tests/canon", "tests/tuner"]


def test_guard_data_is_protected() -> None:
    from orchestra.canon.project_config import load_project_config
    from orchestra.conductor.verification.review.path_match import is_protected

    patterns = list(load_project_config(REPO_ROOT).trust_surface_paths)
    for relative in ("tests/payload_read_baseline.json", "tests/payload_readers.txt"):
        assert is_protected(relative, patterns), relative

import ast
from pathlib import Path

import pytest

from tests.guard_scan import GuardScanError
from tests.payload_reads_support import count_reads, direct_reads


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
    assert reads_in('x = record.payload.get("a")\n') == 1
    assert reads_in('x = row_payload["a"]\n') == 1
    assert reads_in('x = self.event_payload.get("a")\n') == 1


def test_get_on_record_payload_result_is_a_direct_read() -> None:
    assert reads_in('x = record_payload(r).get("x")\n') == 2
    assert reads_in('x = record_payload(r)["x"]\n') == 2


def test_payload_write_is_not_a_direct_read() -> None:
    assert reads_in('payload["k"] = v\n') == 0
    assert reads_in('record.payload["k"] = v\n') == 0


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

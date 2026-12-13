from __future__ import annotations

import json
from collections.abc import Callable
from subprocess import CompletedProcess

import helpers as h
import pytest

Cli = Callable[..., CompletedProcess[str]]


@pytest.fixture()
def defs() -> dict[str, dict]:
    return h.schema_defs()


def _record(cli: Cli, defs: dict[str, dict], record_type: str, **payload: str) -> dict:
    return h.create_generic_record(cli, defs, record_type, extra_payload=payload)


def test_work_item_accepts_write_root(cli: Cli, defs: dict[str, dict]) -> None:
    item = _record(cli, defs, "score:work-item", write_root="/tmp/wt")
    assert item["payload"]["write_root"] == "/tmp/wt"
    assert "write_root" not in defs["score:work-item"]["required"]


def test_execution_report_without_assignment(cli: Cli, defs: dict[str, dict]) -> None:
    assert "assignment" not in defs["conductor:execution-report"]["required"]
    report = h.create_generic_record(cli, defs, "conductor:execution-report")
    assert "assignment" not in report["payload"]
    assert report["payload"]["work_item"]


def test_assignment_and_amendment_cannot_be_created(cli: Cli, defs: dict[str, dict]) -> None:
    item = h.create_generic_record(cli, defs, "score:work-item")
    for record_type in ("conductor:assignment", "conductor:assignment-amendment"):
        result = cli(
            "create",
            "--type",
            record_type,
            "--subject",
            "retired-write",
            "--payload",
            json.dumps({"work_item": item["subject"]}),
        )
        assert result.returncode != 0
        assert "retired" in result.stdout + result.stderr

"""Work items keep an optional attempts count."""

from __future__ import annotations

import helpers as h


def test_attempts_is_optional_on_work_item():
    work_item = h.record_def("work-item")
    assert "attempts" in work_item["payload"]
    assert "attempts" in work_item["optional_payload"]
    assert "attempts" not in (work_item.get("payload_enum") or {})

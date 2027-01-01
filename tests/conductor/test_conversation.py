"""One conversation from the transcript of each supported agent."""

from __future__ import annotations

import json

from orchestra.canon.types import JsonObject
from orchestra.conductor.agents.conversation import read_conversation


def _lines(*events: JsonObject) -> bytes:
    return "".join(json.dumps(event) + "\n" for event in events).encode()


def _claude(*content: JsonObject, role: str = "assistant") -> JsonObject:
    return {
        "type": role,
        "timestamp": "2026-01-01T00:00:10Z",
        "message": {"content": list(content)},
    }


def test_claude_messages_and_commands() -> None:
    raw = _lines(
        {"type": "system", "subtype": "init"},
        _claude({"type": "text", "text": "I run the tests."}),
        _claude(
            {
                "type": "tool_use",
                "id": "t1",
                "name": "Bash",
                "input": {"command": "cd /home/me/shop/.worktrees/p1 && pytest"},
            }
        ),
        _claude(
            {
                "type": "tool_result",
                "tool_use_id": "t1",
                "is_error": True,
                "content": "Exit code 2\nboom",
            },
            role="user",
        ),
        _claude(
            {
                "type": "tool_use",
                "id": "t2",
                "name": "Edit",
                "input": {"file_path": "a.py", "old_string": "x = 1", "new_string": "x = 2\ny = 3"},
            }
        ),
    )

    say, run, edit = read_conversation(raw).entries

    assert (say.kind, say.text) == ("say", "I run the tests.")
    assert (run.verb, run.text, run.failed, run.exit_code) == ("Run", "pytest", True, 2)
    assert not run.running
    assert (edit.verb, edit.text, edit.added, edit.removed) == ("Edit", "a.py", 2, 1)
    assert edit.running


def test_cursor_tool_calls() -> None:
    started: JsonObject = {
        "type": "tool_call",
        "subtype": "started",
        "call_id": "c1",
        "timestamp_ms": 5_000,
        "tool_call": {"shellToolCall": {"args": {"command": "ls"}}},
    }
    completed: JsonObject = {
        "type": "tool_call",
        "subtype": "completed",
        "call_id": "c1",
        "timestamp_ms": 7_000,
        "tool_call": {
            "shellToolCall": {
                "result": {"success": {"exitCode": 0, "stdout": "a.py", "stderr": ""}}
            }
        },
    }

    (entry,) = read_conversation(_lines(started, completed)).entries

    assert (entry.verb, entry.text, entry.output) == ("Run", "ls", "a.py")
    assert (entry.at, entry.ended_at, entry.failed) == (5.0, 7.0, False)


def test_codex_items() -> None:
    command: JsonObject = {
        "id": "i1",
        "type": "command_execution",
        "command": "/usr/bin/zsh -lc 'uv run pytest'",
    }
    raw = _lines(
        {"type": "thread.started", "thread_id": "t"},
        {"type": "item.started", "item": command},
        {
            "type": "item.completed",
            "item": {**command, "aggregated_output": "1 failed", "exit_code": 1},
        },
        {"type": "item.completed", "item": {"id": "i2", "type": "agent_message", "text": "Done."}},
    )

    run, say = read_conversation(raw).entries

    assert (run.text, run.output, run.failed) == ("uv run pytest", "1 failed", True)
    assert say.text == "Done."


def _opencode_tool(call: str, tool: str, state: JsonObject) -> JsonObject:
    return {
        "type": "tool_use",
        "timestamp": 9_000,
        "part": {"type": "tool", "id": call, "tool": tool, "state": state},
    }


def test_opencode_messages_and_tools() -> None:
    raw = _lines(
        {"type": "step_start", "timestamp": 1_000, "part": {"type": "step-start"}},
        {"type": "text", "timestamp": 2_000, "part": {"type": "text", "text": "I run the tests."}},
        _opencode_tool(
            "c1",
            "shell",
            {
                "status": "completed",
                "input": {"command": "cd /home/me/shop/.worktrees/p1 && pytest"},
                "output": "1 failed",
                "metadata": {"metadata": {"exit": 1}},
                "time": {"start": 3_000, "end": 5_000},
            },
        ),
        _opencode_tool(
            "c2",
            "edit",
            {
                "status": "completed",
                "input": {"path": "/home/me/shop/.worktrees/p1/a.py"},
                "output": "Edited a.py (1 replacement)",
                "metadata": {
                    "metadata": {
                        "files": [
                            {
                                "patch": "Index: a.py\n--- a.py\n+++ a.py\n@@ -1 +1,2 @@\n-x\n+y\n+z",
                                "additions": 2,
                                "deletions": 1,
                            }
                        ]
                    }
                },
            },
        ),
        _opencode_tool(
            "c3",
            "read",
            {"status": "completed", "input": {"path": "b.py"}, "output": "1: secret"},
        ),
        _opencode_tool(
            "c4",
            "read",
            {"status": "error", "input": {"path": "c.py"}, "error": {"message": "File not found"}},
        ),
    )

    say, run, edit, read, missing = read_conversation(raw).entries

    assert (say.kind, say.text, say.at) == ("say", "I run the tests.", 2.0)
    assert (run.verb, run.text, run.output) == ("Run", "pytest", "1 failed")
    assert (run.at, run.ended_at, run.failed, run.exit_code) == (3.0, 5.0, True, 1)
    assert not run.running
    assert (edit.verb, edit.text, edit.added, edit.removed) == ("Edit", "a.py", 2, 1)
    assert edit.output == "@@ -1 +1,2 @@\n-x\n+y\n+z"
    assert (read.verb, read.text, read.output, read.failed) == ("Read", "b.py", "", False)
    assert (missing.failed, missing.output) == (True, "File not found")


def test_an_opencode_error_keeps_its_time() -> None:
    raw = _lines({"type": "error", "timestamp": 4_000, "error": {"message": "usage limit"}})

    (entry,) = read_conversation(raw).entries

    assert (entry.kind, entry.text, entry.at) == ("error", "usage limit", 4.0)


def test_a_reader_continues_from_its_offset() -> None:
    start = _lines(
        _claude({"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}})
    )
    end = _lines(
        _claude({"type": "tool_result", "tool_use_id": "t1", "content": "a.py"}, role="user"),
        _claude({"type": "text", "text": "One file."}),
    )

    first = read_conversation(start + end[:20])
    second = read_conversation(end, first.offset)

    assert first.offset == len(start)
    assert first.entries[0].running
    assert [(item.id, item.output) for item in second.ends] == [("t1", "a.py")]
    assert [item.text for item in second.entries] == ["One file."]
    assert second.offset == len(start + end)
    assert {item.id for item in first.entries}.isdisjoint(item.id for item in second.entries)


def test_plain_output_and_errors_stay_visible() -> None:
    raw = b"Warning: slow disk\n" + _lines({"type": "error", "message": "usage limit"})

    assert [(item.kind, item.text) for item in read_conversation(raw).entries] == [
        ("raw", "Warning: slow disk"),
        ("error", "usage limit"),
    ]


def test_a_final_result_stands_in_for_missing_messages() -> None:
    raw = _lines({"type": "result", "result": "All tasks are done."})

    (entry,) = read_conversation(raw).entries

    assert (entry.kind, entry.text) == ("say", "All tasks are done.")

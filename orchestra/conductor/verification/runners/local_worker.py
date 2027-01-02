"""Run the test groups of one local check runner in its own process."""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from pathlib import Path
from types import FrameType

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.tools import CliTool, pinned_code
from orchestra.tools.errors import OrchestraError
from orchestra.tuner.plugins.work import GroupReport, TestGroup


class _Cancelled(OrchestraError):
    pass


def _raise_cancelled(signum: int, frame: FrameType | None) -> None:
    raise _Cancelled


def _combine(stdout: str, stderr: str) -> str:
    return "\n".join(part for part in (stdout, stderr) if part)


def _groups(value: JsonValue) -> tuple[TestGroup, ...]:
    if not isinstance(value, list):
        raise ValueError("local runner request groups must be a list")
    return tuple(TestGroup.from_json(item) for item in value)


def run(directory: Path) -> int:
    signal.signal(signal.SIGTERM, _raise_cancelled)
    started = time.monotonic()
    groups: list[JsonValue] = []
    root_text: str | None = None
    try:
        request: JsonValue = json.loads((directory / "request.json").read_text(encoding="utf-8"))
        if not isinstance(request, dict):
            raise ValueError("local runner request is not a JSON object")
        root_value = request.get("root")
        if not isinstance(root_value, str):
            raise ValueError("local runner request has no root")
        root_text = root_value
        root = Path(root_value)
        work_groups = _groups(request.get("groups", []))
        live_value = request.get("live_output")
        if live_value is not None and not isinstance(live_value, str):
            raise ValueError("local runner request has an invalid live_output")
        live = None if live_value is None else Path(live_value)
        keep_going = request.get("continue_after_failure", request.get("keep_going", False))
        if not isinstance(keep_going, bool):
            raise ValueError("local runner request has an invalid continue_after_failure")
        env = pinned_code.without_pin(os.environ)
        env.pop("PYTHONPATH", None)
        env.pop("PYTEST_ADDOPTS", None)
        env.pop("CI", None)
        if live is not None:
            env["PYTHONUNBUFFERED"] = "1"
        for index, group in enumerate(work_groups):
            report_path = directory / f"report-{index}.xml"
            report_path.write_text("", encoding="utf-8")
            argv = [part.replace("{report}", str(report_path)) for part in group.argv]
            result = CliTool(root, timeout=None, env=env).capture_group(argv, mirror=live)
            junit = report_path.read_text(encoding="utf-8", errors="replace")
            report = GroupReport(
                group.files,
                result.returncode,
                _combine(result.stdout, result.stderr),
                junit,
            )
            groups.append(report.to_json())
            if result.returncode != 0 and not keep_going:
                break
        answer: JsonObject = {
            "groups": groups,
            "run_s": time.monotonic() - started,
            "cancelled": False,
            "root": root_text,
        }
    except _Cancelled:
        answer = {
            "groups": groups,
            "run_s": time.monotonic() - started,
            "cancelled": True,
        }
        if root_text is not None:
            answer["root"] = root_text
    except Exception as error:  # noqa: BLE001 -- written to the result for the parent
        answer = {
            "error": f"{type(error).__name__}: {error}",
            "run_s": time.monotonic() - started,
        }
        if root_text is not None:
            answer["root"] = root_text
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    (directory / "result.json").write_text(json.dumps(answer, sort_keys=True), encoding="utf-8")
    return 1 if "error" in answer else 0


def main() -> int:
    if len(sys.argv) != 2:
        return 2
    return run(Path(sys.argv[1]))


if __name__ == "__main__":
    raise SystemExit(main())

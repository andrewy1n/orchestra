"""Run one plugin check in its own process and write the result as JSON."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from orchestra.canon.types import JsonObject
from orchestra.conductor.verification.levels.plugin_run import (
    PluginRun,
    PluginTimeout,
    invoke,
    request_from_json,
)
from orchestra.config.project_config import load_project_config


def run(directory: Path) -> int:
    request = request_from_json((directory / "request.json").read_text(encoding="utf-8"))
    config = load_project_config(request.root)
    invocation = PluginRun(
        config,
        request.kind,
        request.domain,
        request.base,
        request.phase,
        request.earlier,
        request.live_output,
    )
    answer: JsonObject
    try:
        result = invoke(
            request.root,
            config.checks[request.check_id],
            request.plugin_id,
            request.revision,
            invocation,
        )
        answer = {"verdict": result.verdict, "output": result.output}
    except PluginTimeout:
        answer = {"timed_out": True}
    except Exception as error:
        answer = {"error": f"{type(error).__name__}: {error}"}
    (directory / "result.json").write_text(json.dumps(answer), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(run(Path(sys.argv[1])))

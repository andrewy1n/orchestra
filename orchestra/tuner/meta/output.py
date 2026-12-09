"""Structured JSON output and capped text rendering for the meta-verifiers."""

from __future__ import annotations

import json

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.tuner.plugins.api import PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult, Verdict

DEFAULT_LIMIT = 10


def require_calibration(context: PluginContext) -> None:
    if context.kind is None or context.domain is None:
        raise ValueError("a meta-verifier needs the phase kind and domain")


def envelope(
    plugin_id: str, context: PluginContext, summary: str, payload: JsonObject
) -> JsonObject:
    return {
        "plugin": plugin_id,
        "kind": context.kind,
        "domain": context.domain,
        "base": context.base_revision,
        "head": context.phase_head,
        **payload,
        "summary": summary,
    }


def outcome(
    verdict: Verdict,
    plugin_id: str,
    context: PluginContext,
    summary: str,
    payload: JsonObject | None = None,
) -> TechniqueResult:
    return TechniqueResult(
        verdict=verdict, output=envelope(plugin_id, context, summary, payload or {})
    )


def dump_json(output: JsonObject) -> str:
    return json.dumps(output, indent=2, sort_keys=True)


def render(output: JsonObject, *, limit: int = DEFAULT_LIMIT) -> str:
    title = _text(output.get("plugin")) or "meta"
    lines = [f"{title}: {_text(output.get('summary'))}".rstrip()]
    for key, value in output.items():
        if isinstance(value, list) and value:
            lines.append(f"{key} ({len(value)}):")
            lines.extend(f"- {_line(item)}" for item in value[:limit])
            if len(value) > limit:
                lines.append(f"- ... {len(value) - limit} more in the check-run body")
    return "\n".join(lines)


def _text(value: JsonValue | None) -> str:
    return value if isinstance(value, str) else ""


def _line(value: JsonValue) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True)

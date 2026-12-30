"""Require the temporary advisory disposition on the meta-verifiers that must not block."""

from __future__ import annotations

from orchestra.config.project_config import ProjectConfig

ADVISORY_PLUGINS = ("meta-base-replay", "meta-diff-coverage", "meta-sensitivity")


def require_advisory(config: ProjectConfig, plugin_id: str) -> None:
    """Fail when an advisory meta-verifier is missing or is not disposition advise."""
    if plugin_id not in ADVISORY_PLUGINS:
        raise ValueError(f"{plugin_id} is not an advisory meta-verifier")
    matches = [check for check in config.checks.values() if check.plugin == plugin_id]
    if not matches:
        raise ValueError(f'{plugin_id} has no check; set disposition = "advise"')
    for check in matches:
        if check.disposition != "advise":
            raise ValueError(
                f'[checks.{check.id}] must set disposition = "advise" '
                f"while {plugin_id} is advisory, got {check.disposition!r}"
            )

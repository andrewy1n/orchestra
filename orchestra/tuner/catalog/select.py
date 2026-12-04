from __future__ import annotations

from dataclasses import dataclass

from orchestra.canon.project_config import (
    DEFAULT_GATE,
    CheckSpec,
    LevelSpec,
    ProjectConfig,
    effective_gate,
)

FIRED_TRIGGERS: frozenset[str] = frozenset(
    {
        "edit",
        "commit",
        "spec-approve",
        "design-approve",
        "plan-approve",
        "task-close",
        "phase-verify",
        "land",
    }
)
GATING_TRIGGERS: frozenset[str] = frozenset(
    {"spec-approve", "design-approve", "plan-approve", "phase-verify", "land"}
)


@dataclass(frozen=True)
class SelectedCheck:
    check: CheckSpec
    gate: str
    levels: tuple[str, ...]


def resolve_gate(check: CheckSpec, level: LevelSpec) -> str:
    return effective_gate(check, level)


def select_checks(
    config: ProjectConfig, trigger: str, quarantined: frozenset[str] = frozenset()
) -> tuple[SelectedCheck, ...]:
    order: list[str] = []
    gates: dict[str, str] = {}
    levels: dict[str, list[str]] = {}
    for level in config.levels.values():
        if level.trigger != trigger:
            continue
        for check_id in level.checks:
            gate = (
                "advise"
                if check_id in quarantined
                else resolve_gate(config.checks[check_id], level)
            )
            if check_id not in gates:
                order.append(check_id)
                gates[check_id] = gate
                levels[check_id] = []
            elif gate == "block":
                gates[check_id] = "block"
            levels[check_id].append(level.name)
    return tuple(SelectedCheck(config.checks[i], gates[i], tuple(levels[i])) for i in order)


def validate_catalog(config: ProjectConfig) -> tuple[str, ...]:
    warnings: list[str] = []
    for check in config.checks.values():
        placements = [lv for lv in config.levels.values() if check.id in lv.checks]
        if placements:
            blocking = any(resolve_gate(check, lv) == "block" for lv in placements)
        else:
            blocking = (check.gate or DEFAULT_GATE) == "block"
        if blocking and not any(lv.trigger in GATING_TRIGGERS for lv in placements):
            warnings.append(
                f"blocking check {check.id} is in no level bound to land, "
                "phase-verify or an approve trigger"
            )
    for level in config.levels.values():
        if level.trigger not in FIRED_TRIGGERS:
            warnings.append(
                f"level {level.name} binds to trigger {level.trigger}, which is not fired yet"
            )
    return tuple(warnings)

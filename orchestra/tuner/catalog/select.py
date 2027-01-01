from __future__ import annotations

from dataclasses import dataclass, replace

from orchestra.config.project_config import (
    CheckSpec,
    LevelSpec,
    ProjectConfig,
    effective_disposition,
    effective_gate,
)

FIRED_TRIGGERS: frozenset[str] = frozenset(
    {
        "edit",
        "commit",
        "task-close",
        "phase-verify",
        "land",
    }
)
GATING_TRIGGERS: frozenset[str] = frozenset({"phase-verify", "land"})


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
    selected = tuple(SelectedCheck(config.checks[i], gates[i], tuple(levels[i])) for i in order)
    if trigger != "phase-verify" or config.verification.full_suite != "ci":
        return selected
    return _affected_for_suites(config, selected, quarantined)


def _affected_for_suites(
    config: ProjectConfig, selected: tuple[SelectedCheck, ...], quarantined: frozenset[str]
) -> tuple[SelectedCheck, ...]:
    """Put a blocking test-impacted in place of the suites that only CI runs."""
    suites = frozenset(config.verification.suites) - {"test-impacted"}
    moved = tuple(item for item in selected if item.check.id in suites)
    kept = [item for item in selected if item.check.id not in suites]
    present = next((item for item in kept if item.check.id == "test-impacted"), None)
    names = [name for item in (*moved, *((present,) if present else ())) for name in item.levels]
    if not names:
        names = [lv.name for lv in config.levels.values() if lv.trigger == "phase-verify"][:1]
    affected = SelectedCheck(
        replace(config.checks["test-impacted"], disposition="block"),
        "advise" if "test-impacted" in quarantined else "block",
        tuple(dict.fromkeys(names)),
    )
    if present is not None:
        kept[kept.index(present)] = affected
    else:
        before = selected.index(moved[0]) if moved else len(kept)
        kept.insert(min(before, len(kept)), affected)
    return tuple(kept)


def validate_catalog(config: ProjectConfig) -> tuple[str, ...]:
    warnings: list[str] = []
    for check in config.checks.values():
        placements = [lv for lv in config.levels.values() if check.id in lv.checks]
        if placements:
            blocking = any(resolve_gate(check, lv) == "block" for lv in placements)
        else:
            blocking = effective_disposition(check) == "block"
        if blocking and not any(lv.trigger in GATING_TRIGGERS for lv in placements):
            warnings.append(
                f"blocking check {check.id} is in no level bound to land or phase-verify"
            )
    for level in config.levels.values():
        if level.trigger not in FIRED_TRIGGERS:
            warnings.append(
                f"level {level.name} binds to trigger {level.trigger}, which is not fired yet"
            )
    return tuple(warnings)

from __future__ import annotations

from collections.abc import Sequence

from orchestra.canon.project_config import ProjectConfig
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.score.facts.work_item_facts import record_phase
from orchestra.score.lookups import (
    current_phase,
    dependencies,
    direct_corrected_ids,
    phase_versions,
    readable_acceptances,
)
from orchestra.score.planning.analyze import analyze_phase
from orchestra.score.planning.work_item import readable_work_items
from orchestra.tuner.plugins.api import AnalysisStage, PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult

_WORK_ITEM = "score:work-item"


def stage_records(
    records: Sequence[Record], phase: str, stage: AnalysisStage
) -> tuple[Record, ...]:
    types = {"score:specification", _WORK_ITEM, "score:acceptance"}
    if stage != "spec":
        types.add("score:design")
    if stage != "plan":
        types.add("score:continuity-question")
    records = readable_acceptances(readable_work_items(records))
    own = phase_versions(phase, records) + [
        record
        for record in records
        if record["record_type"] in types and record_phase(record) == phase
    ]
    named = {
        name
        for record in own
        if record["record_type"] == _WORK_ITEM
        for name in dependencies(record)
    }
    selected = {record["id"] for record in own} | {
        record["id"]
        for record in records
        if record["record_type"] == _WORK_ITEM
        and (record["id"] in named or record["subject"] in named)
    }
    return tuple(
        record
        for record in records
        if record["id"] in selected or selected & direct_corrected_ids((record,))
    )


class AnalyzeTechnique:
    def validate_config(self, config: ProjectConfig) -> None:
        del config

    def execution_definition(self, config: ProjectConfig) -> JsonObject:
        del config
        return {"analyze_contract": 1}

    def run(self, config: ProjectConfig, context: PluginContext) -> TechniqueResult:
        if context.phase is None or context.analysis_stage is None:
            raise ValueError("analyze plugin requires a phase and an analysis stage")
        if current_phase(context.phase, context.phase_records) is None:
            raise ValueError(f"analyze plugin found no phase record for {context.phase}")
        report = analyze_phase(
            context.phase_records, context.phase, context.analysis_stage, config.executor_settings
        )
        findings: list[JsonValue] = [{**finding.to_dict()} for finding in report.findings]
        return TechniqueResult(
            verdict="pass" if report.ok else "fail", output={"findings": findings}
        )

    def validate_result(self, result: TechniqueResult) -> None:
        findings = result.output.get("findings")
        if not isinstance(findings, list):
            raise ValueError("analyze plugin output must list findings")
        has_error = False
        for finding in findings:
            if not isinstance(finding, dict):
                raise ValueError("analyze plugin findings must be objects")
            has_error = has_error or finding.get("severity") == "error"
        if (result.verdict == "pass") == has_error:
            raise ValueError("analyze plugin verdict does not match its findings")

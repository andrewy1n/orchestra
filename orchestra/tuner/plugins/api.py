"""Stage dispatch for the built-in verification plugins."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from orchestra.canon.extensions import (
    PluginDescriptor,
    list_plugins,
)
from orchestra.canon.project_config import (
    ProjectConfig,
    StageName,
)
from orchestra.canon.types import JsonObject, Record
from orchestra.tuner.plugins.runner import run_tests
from orchestra.tuner.plugins.technique import (
    ReplayRequest,
    TechniqueResult,
    VerificationTechnique,
)

AnalysisStage = Literal["spec", "design", "plan"]


@dataclass(frozen=True)
class PluginContext:
    root: Path
    stage: StageName
    revision: str
    tests: tuple[str, ...] = ()
    review_records: tuple[JsonObject, ...] = ()
    phase_diff: str = ""
    base_revision: str = "main"
    phase_head: str = "HEAD"
    reviewer_output: str | None = None
    phase: str | None = None
    analysis_stage: AnalysisStage | None = None
    phase_records: tuple[Record, ...] = ()


@dataclass(frozen=True)
class PluginResult:
    plugin_id: str
    stage: StageName
    revision: str
    result: str
    runner_digest: str | None
    output: JsonObject
    execution_identity: JsonObject
    execution_digest: str


@runtime_checkable
class BuiltinPlugin(VerificationTechnique, Protocol):
    def run(self, config: ProjectConfig, context: PluginContext) -> TechniqueResult: ...


class UnitPlugin:
    plugin_id: str = "unit"

    def validate_config(self, config: ProjectConfig) -> None:
        del config

    def execution_definition(self, config: ProjectConfig) -> JsonObject:
        return {"runner_argv": list(config.runner)}

    def run(self, config: ProjectConfig, context: PluginContext) -> TechniqueResult:
        if not context.tests:
            raise ValueError("unit plugin requires at least one test id")
        outcomes = run_tests(context.root, context.tests, config.runner)
        result = "pass" if all(outcome == "passed" for outcome in outcomes.values()) else "fail"
        output: JsonObject = {test_id: outcome for test_id, outcome in outcomes.items()}
        return TechniqueResult(verdict=result, output=output)

    def validate_result(self, result: TechniqueResult) -> None:
        if any(
            outcome not in ("passed", "assertion_failed", "errored", "not_run")
            for outcome in result.output.values()
        ):
            raise ValueError("unit plugin output must map test ids to valid outcomes")

    def replay(self, request: ReplayRequest) -> dict[str, str]:
        return run_tests(request.root, request.test_ids, request.runner)


def registered_plugin_ids() -> tuple[str, ...]:
    return tuple(sorted(descriptor.plugin_id for descriptor in resolve_plugin_catalog()))


def resolve_plugin_catalog() -> tuple[PluginDescriptor, ...]:
    return list_plugins("tuner.verify")

from __future__ import annotations

from orchestra.canon.types import JsonObject
from orchestra.conductor.verification.review.reviewer import (
    canonical_review,
    validate_reviewer_output,
)
from orchestra.config.project_config import ProjectConfig, load_review_rules
from orchestra.tuner.plugins.api import PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult


class ReviewTechnique:
    def validate_config(self, config: ProjectConfig) -> None:
        del config

    def execution_definition(self, config: ProjectConfig) -> JsonObject:
        del config
        return {"reviewer_contract": 2}

    def run(self, config: ProjectConfig, context: PluginContext) -> TechniqueResult:
        if context.reviewer_output is None or not context.reviewer_output.strip():
            raise ValueError("review plugin requires structured output from the host reviewer")
        rules = load_review_rules(context.root, config.review.rules)
        parsed, canonical = canonical_review(context.reviewer_output, rule_names=rules)
        verdict = parsed["verdict"]
        return TechniqueResult(
            verdict="pass" if verdict == "PASS" else "fail",
            output={"verdict": verdict, "reviewer_output": canonical},
        )

    def validate_result(self, result: TechniqueResult) -> None:
        verdict = result.output.get("verdict")
        reviewer_output = result.output.get("reviewer_output")
        if verdict not in ("PASS", "NEEDS_WORK") or not isinstance(reviewer_output, str):
            raise ValueError("review plugin output does not contain a valid reviewer result")
        try:
            parsed = validate_reviewer_output(reviewer_output)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "review plugin output does not contain a valid reviewer result"
            ) from exc
        if (result.verdict == "pass") != (verdict == "PASS") or parsed["verdict"] != verdict:
            raise ValueError("review plugin verdict does not match the reviewer result")

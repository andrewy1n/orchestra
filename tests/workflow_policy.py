import re
from collections.abc import Mapping
from pathlib import Path
from typing import Literal, TypedDict

import yaml

Rule = Literal["R7", "R8", "R9"]


class PolicyException(TypedDict):
    rule: Rule
    reason: str


ExceptionKey = tuple[str, str, str]

POLICY_EXCEPTIONS: dict[ExceptionKey, PolicyException] = {
    ("ci.yml", "semgrep", "Review broad exception handlers"): {
        "rule": "R8",
        "reason": "advisory by design: findings go to the step summary and never fail the job",
    },
}

OUTCOME_REFERENCE = re.compile(r"steps\.[\w-]+\.(?:outcome|conclusion)\b")


def load_workflows(directory: Path) -> dict[str, str]:
    paths = sorted([*directory.glob("*.yml"), *directory.glob("*.yaml")])
    return {path.name: path.read_text(encoding="utf-8") for path in paths}


SEMGREP_SCAN = re.compile(r"\bsemgrep(?:@\S+)? scan\b")


def _is_semgrep_scan_without_error(run: object) -> bool:
    if not isinstance(run, str) or not SEMGREP_SCAN.search(run):
        return False
    return "--test" not in run and "--error" not in run


def _node_rules(node: Mapping[object, object], *, is_step: bool) -> list[Rule]:
    rules: list[Rule] = []
    if "continue-on-error" in node and node["continue-on-error"] is not False:
        rules.append("R7")
    if is_step and _is_semgrep_scan_without_error(node.get("run")):
        rules.append("R8")
    condition = node.get("if")
    if (
        isinstance(condition, str)
        and "failure()" in condition
        and not OUTCOME_REFERENCE.search(condition)
    ):
        rules.append("R9")
    return rules


def _violations(name: str, text: str) -> tuple[list[tuple[ExceptionKey, Rule]], list[str]]:
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError as error:
        return [], [f"{name}: unparsable workflow: {error}"]
    if not isinstance(document, dict):
        return [], [f"{name}: unparsable workflow: top level is not a mapping"]
    jobs = document.get("jobs")
    if not isinstance(jobs, dict):
        return [], [f"{name}: unparsable workflow: jobs is not a mapping"]
    found: list[tuple[ExceptionKey, Rule]] = []
    errors: list[str] = []
    for job_id, job in jobs.items():
        if not isinstance(job, dict):
            errors.append(f"{name}: unparsable workflow: job {job_id} is not a mapping")
            continue
        found.extend(((name, str(job_id), ""), rule) for rule in _node_rules(job, is_step=False))
        steps = job.get("steps", [])
        if not isinstance(steps, list):
            errors.append(f"{name}: unparsable workflow: steps of {job_id} is not a list")
            continue
        for index, step in enumerate(steps):
            if not isinstance(step, dict):
                errors.append(f"{name}: unparsable workflow: step {index} of {job_id}")
                continue
            label = step.get("name")
            step_name = label if isinstance(label, str) and label else str(index)
            found.extend(
                ((name, str(job_id), step_name), rule) for rule in _node_rules(step, is_step=True)
            )
    return found, errors


def problems(
    texts: Mapping[str, str], exceptions: Mapping[ExceptionKey, PolicyException]
) -> list[str]:
    report: list[str] = []
    matched: set[ExceptionKey] = set()
    for name, text in texts.items():
        found, errors = _violations(name, text)
        report.extend(errors)
        for key, rule in found:
            allowed = exceptions.get(key)
            if allowed is not None and allowed["rule"] == rule:
                matched.add(key)
                continue
            report.append(f"{rule}: {key[0]} job {key[1]} step {key[2] or '(job)'} breaks policy")
    for key, allowed in exceptions.items():
        if not allowed["reason"].strip():
            report.append(f"{allowed['rule']}: exception for {key} has no reason")
        if key not in matched:
            report.append(f"{allowed['rule']}: stale exception for {key} matches no violation")
    return report

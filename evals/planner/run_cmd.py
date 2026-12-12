from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TypeAlias

from evals.planner.calibrate_cmd import (
    CALIBRATION,
    JUDGE_SOURCES,
    CallLog,
    CampaignStop,
    add_arguments,
    case_set_hash,
    encode_scores,
    prompt_commit,
    read_object,
    write_json,
)
from evals.planner.calls import Plan, deviation_call, equivalence_call, planner_call
from evals.planner.cases import Case, CaseSetError, load_case_set
from orchestra.canon.errors import StoreError
from orchestra.conductor.briefs.render import SKILL_TABLE
from orchestra.tools import JsonValue, RunFn, ToolError

SubParsers: TypeAlias = "argparse._SubParsersAction[argparse.ArgumentParser]"
RUNS = (1, 2)
PLANNER_SOURCES = (
    *(f"orchestra/conductor/briefs/sections/{s.name}.md" for s in SKILL_TABLE["plan"]),
    "orchestra/conductor/briefs/render.py",
    "evals/planner/calls.py",
    "skills/plan",
)
_MIN_AGREEMENT = 0.9


def register(subparsers: SubParsers) -> None:
    add_arguments(subparsers.add_parser("run", help="run the planner on each case and judge it"))


def _require_calibration(
    campaign_dir: Path, model: str, judge_commit: str, expected_case_set_hash: str
) -> None:
    path = campaign_dir / CALIBRATION
    saved = read_object(path) if path.is_file() else {}
    if (
        saved.get("model") != model
        or saved.get("judge_prompt_commit") != judge_commit
        or saved.get("case_set_hash") != expected_case_set_hash
    ):
        raise CampaignStop(
            f"no calibration for model {model!r}, judge commit {judge_commit} and case set "
            f"{expected_case_set_hash}; run calibrate"
        )
    agreement = saved.get("agreement")
    if not isinstance(agreement, float) or agreement < _MIN_AGREEMENT:
        raise CampaignStop(f"calibration agreement {agreement} is below {_MIN_AGREEMENT}")


def _check_resume(path: Path, expected: dict[str, JsonValue]) -> None:
    saved = read_object(path)
    for key, value in expected.items():
        if saved.get(key) != value:
            raise CampaignStop(f"campaign {key} differs: saved {saved.get(key)!r}, now {value!r}")


def _pending(folder: Path) -> int:
    plans = [folder / f"plan-{number}.json" for number in RUNS]
    plan_pending = [not path.is_file() for path in plans]
    judges = [folder / f"judge-{number}.json" for number in RUNS]
    judge_pending = sum(not path.is_file() for path in judges)
    equivalence = folder / "equivalence.json"
    equivalence_pending = not equivalence.is_file()
    return sum(plan_pending) + judge_pending + int(equivalence_pending)


def _call_paths(folder: Path) -> list[Path]:
    return [
        *(folder / f"plan-{number}.json" for number in RUNS),
        *(folder / f"judge-{number}.json" for number in RUNS),
        folder / "equivalence.json",
    ]


def _encode_plan(plan: Plan) -> JsonValue:
    return {
        "blueprint": plan["blueprint"],
        "work_items": [
            {
                "subject": item["subject"],
                "title": item["title"],
                "requirements": list(item["requirements"]),
                "depends_on": list(item["depends_on"]),
                "body": item["body"],
            }
            for item in plan["work_items"]
        ],
    }


def _blueprint(plan: JsonValue) -> str:
    blueprint = plan.get("blueprint") if isinstance(plan, dict) else None
    if not isinstance(blueprint, str):
        raise ValueError("saved plan has no blueprint")
    return blueprint


def _run_case(
    case: Case,
    folder: Path,
    model: str,
    run: RunFn,
    repo: Path,
    log: CallLog,
    sandbox: bool,
) -> None:
    blueprints: dict[int, str] = {}
    for number in RUNS:
        plan = log.fetch(
            folder / f"plan-{number}.json",
            lambda: planner_call(case, model, run, source_repo=repo, sandbox=sandbox),
            _encode_plan,
            keep_incomplete=True,
        )
        if plan is not None:
            blueprints[number] = _blueprint(plan)
    for number, blueprint in blueprints.items():
        log.fetch(
            folder / f"judge-{number}.json",
            lambda blueprint=blueprint: deviation_call(
                case, blueprint, model, run, source_repo=repo
            ),
            encode_scores,
            keep_incomplete=True,
        )
    if len(blueprints) == len(RUNS):
        log.fetch(
            folder / "equivalence.json",
            lambda: equivalence_call(blueprints[1], blueprints[2], model, run, source_repo=repo),
            str,
            keep_incomplete=True,
        )


def _campaign(args: argparse.Namespace, run: RunFn, confirm: Callable[[str], bool]) -> None:
    repo: Path = args.repo
    campaign_dir: Path = args.campaign_dir
    model: str = args.model
    cases = load_case_set(args.cases)
    expected: dict[str, JsonValue] = {
        "model": model,
        "planner_prompt_commit": prompt_commit(repo, PLANNER_SOURCES),
        "judge_prompt_commit": (judge_commit := prompt_commit(repo, JUDGE_SOURCES)),
        "case_set_hash": (frozen_case_set_hash := case_set_hash(cases)),
    }
    record = campaign_dir / "campaign.json"
    if record.is_file():
        _check_resume(record, expected)
    _require_calibration(campaign_dir, model, judge_commit, frozen_case_set_hash)
    if not record.is_file():
        listed: list[JsonValue] = [
            {"id": case.id, "deviations": [item.id for item in case.deviations]} for case in cases
        ]
        write_json(record, {**expected, "cases": listed})
    folders = {case.id: campaign_dir / "calls" / case.id for case in cases}
    saved_paths = [path for folder in folders.values() for path in _call_paths(folder)]
    log = CallLog(sum(_pending(folder) for folder in folders.values()), confirm, saved_paths)
    for case in cases:
        _run_case(case, folders[case.id], model, run, repo, log, args.sandbox)
    if log.failed:
        print(f"{log.failed} calls failed; run again to retry them")


def run(args: argparse.Namespace, run: RunFn, confirm: Callable[[str], bool]) -> int:
    try:
        _campaign(args, run, confirm)
    except (CampaignStop, CaseSetError, StoreError, ToolError, OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0

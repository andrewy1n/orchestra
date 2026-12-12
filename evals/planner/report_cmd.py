from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

from evals.planner.calibrate_cmd import read_object, verdict_of
from evals.planner.run_cmd import RUNS
from orchestra.tools import JsonValue, RunFn

SubParsers: TypeAlias = "argparse._SubParsersAction[argparse.ArgumentParser]"


@dataclass(frozen=True)
class _CaseScore:
    id: str
    prevented: int
    judged: int
    equivalence: str | None
    incomplete: int


def register(subparsers: SubParsers) -> None:
    parser = subparsers.add_parser("report", help="report scores from a saved campaign")
    parser.add_argument("campaign_dir", type=Path)


def _result(path: Path) -> JsonValue:
    return read_object(path).get("result") if path.is_file() else None


def _score(folder: Path, case_id: str, deviations: list[str]) -> _CaseScore:
    prevented = judged = incomplete = 0
    complete_plans = 0
    for number in RUNS:
        plan = _result(folder / f"plan-{number}.json")
        if plan is None:
            incomplete += 1
            continue
        complete_plans += 1
        scores = _result(folder / f"judge-{number}.json")
        if scores is None:
            incomplete += 1
            continue
        judged += len(deviations)
        prevented += sum(verdict_of(scores, item) == "prevented" for item in deviations)
    equivalence = _result(folder / "equivalence.json")
    if complete_plans == len(RUNS) and not isinstance(equivalence, str):
        incomplete += 1
    return _CaseScore(
        case_id,
        prevented,
        judged,
        equivalence if isinstance(equivalence, str) else None,
        incomplete,
    )


def _listed_cases(campaign_dir: Path) -> list[tuple[str, list[str]]]:
    listed = read_object(campaign_dir / "campaign.json").get("cases")
    if not isinstance(listed, list):
        raise ValueError("campaign.json has no case list")
    cases: list[tuple[str, list[str]]] = []
    for entry in listed:
        if not isinstance(entry, dict):
            raise ValueError("campaign.json has an invalid case")
        case_id = entry.get("id")
        deviations = entry.get("deviations")
        if not isinstance(case_id, str) or not isinstance(deviations, list):
            raise ValueError("campaign.json has an invalid case")
        cases.append((case_id, [item for item in deviations if isinstance(item, str)]))
    return cases


def _share(part: int, whole: int) -> str:
    return f"{part}/{whole} ({part / whole:.0%})" if whole else "n/a"


def run(args: argparse.Namespace, run: RunFn, confirm: Callable[[str], bool]) -> int:
    campaign_dir: Path = args.campaign_dir
    try:
        scores = [
            _score(campaign_dir / "calls" / case_id, case_id, deviations)
            for case_id, deviations in _listed_cases(campaign_dir)
        ]
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    for score in scores:
        print(
            f"{score.id}: prevented {_share(score.prevented, score.judged)}, "
            f"equivalence {score.equivalence or 'n/a'}, incomplete {score.incomplete}"
        )
    compared = [score.equivalence for score in scores if score.equivalence is not None]
    print(
        f"total: prevented "
        f"{_share(sum(s.prevented for s in scores), sum(s.judged for s in scores))}, "
        f"equivalent {_share(compared.count('equivalent'), len(compared))}, "
        f"incomplete {sum(s.incomplete for s in scores)}"
    )
    return 0

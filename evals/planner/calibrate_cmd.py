from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Callable
from dataclasses import asdict, replace
from pathlib import Path
from typing import TypeAlias, TypeVar

from evals.planner.calls import CallResult, DeviationScore, deviation_call
from evals.planner.cases import Case, CaseSetError, apply_edits, load_case_set
from orchestra.tools import JsonValue, RunFn, ToolError
from orchestra.tools.git import Git

SubParsers: TypeAlias = "argparse._SubParsersAction[argparse.ArgumentParser]"
DEFAULT_CASES = Path(__file__).parent / "cases"
JUDGE_SOURCES = ("evals/planner/judge.md",)
CALIBRATION = "calibration.json"
_CASE_FILES = ("case.json", "records.json", "blueprint.md", "calibration.json")
_CHECK_AFTER = 3
T = TypeVar("T")


class CampaignStop(Exception):
    pass


class CallLog:
    def __init__(
        self,
        pending: int,
        confirm: Callable[[str], bool],
        saved_paths: list[Path] | None = None,
    ) -> None:
        self._pending: int = pending
        self._confirm: Callable[[str], bool] = confirm
        self._made, self._tokens = saved_call_history(saved_paths or [])
        self._run_made: int = 0
        self.failed: int = 0

    def fetch(
        self,
        path: Path,
        call: Callable[[], CallResult[T]],
        encode: Callable[[T], JsonValue],
        *,
        keep_incomplete: bool,
        retry_incomplete: bool = False,
    ) -> JsonValue:
        """Return the saved or new result, or None for an incomplete call."""
        if path.is_file():
            saved = read_object(path)
            result = saved.get("result")
            if result is not None or not retry_incomplete:
                return result
        self._ask()
        outcome = call()
        self._made += 1
        self._tokens += outcome.tokens
        self._run_made += 1
        self._pending = max(0, self._pending - 1)
        if outcome.incomplete_reason == "usage_limit":
            raise CampaignStop("usage limit reached; resume the campaign later")
        result = None if outcome.parsed is None else encode(outcome.parsed)
        if outcome.incomplete_reason == "failed":
            self.failed += 1
        elif result is not None or keep_incomplete:
            current: dict[str, JsonValue] = {
                "result": result,
                "tokens": outcome.tokens,
                "incomplete_reason": outcome.incomplete_reason,
            }
            if path.is_file():
                prior = read_object(path)
                history = _attempts(prior)
                history.append(dict(current))
                current["attempts"] = history
            write_json(path, current)
        self._after_call()
        return result

    def _ask(self) -> None:
        if self._run_made == 0 and not self._confirm(
            f"This will make up to {self._pending} model calls. Continue?"
        ):
            raise CampaignStop("declined before the first call")

    def _after_call(self) -> None:
        if self._made == _CHECK_AFTER:
            total_calls = self._made + self._pending
            projected = self._tokens // self._made * total_calls
            if not self._confirm(
                f"After {_CHECK_AFTER} calls the projected total is {projected} tokens "
                f"for up to {total_calls} calls. Continue?"
            ):
                raise CampaignStop("declined after the first calls; saved results stay")


def read_object(path: Path) -> dict[str, JsonValue]:
    value: JsonValue = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return value


def write_json(path: Path, data: dict[str, JsonValue]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _attempts(saved: dict[str, JsonValue]) -> list[JsonValue]:
    attempts = saved.get("attempts")
    if isinstance(attempts, list) and all(isinstance(attempt, dict) for attempt in attempts):
        return list(attempts)
    return [
        {
            "result": saved.get("result"),
            "tokens": saved.get("tokens", 0),
            "incomplete_reason": saved.get("incomplete_reason"),
        }
    ]


def saved_call_history(paths: list[Path]) -> tuple[int, int]:
    made = tokens = 0
    for path in paths:
        if not path.is_file():
            continue
        for attempt in _attempts(read_object(path)):
            if not isinstance(attempt, dict):
                continue
            made += 1
            value = attempt.get("tokens")
            if isinstance(value, int) and not isinstance(value, bool):
                tokens += value
    return made, tokens


def _pending(path: Path) -> bool:
    return not path.is_file() or read_object(path).get("result") is None


def prompt_commit(repo: Path, paths: tuple[str, ...]) -> str:
    git = Git(repo)
    if git.text("status", "--porcelain", "--", *paths):
        raise CampaignStop(f"prompt files have uncommitted changes: {', '.join(paths)}")
    commit = git.text("log", "-1", "--format=%H", "--", *paths)
    if not commit:
        raise CampaignStop(f"no commit holds the prompt files: {', '.join(paths)}")
    return commit


def case_set_hash(cases: list[Case]) -> str:
    digest = hashlib.sha256()
    for case in sorted(cases, key=lambda c: c.id):
        for name in _CASE_FILES:
            digest.update(f"{case.id}/{name}\0".encode())
            digest.update((case.records.parent / name).read_bytes())
            digest.update(b"\0")
    return digest.hexdigest()


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--campaign-dir", type=Path, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--repo", type=Path, default=Path("."))


def register(subparsers: SubParsers) -> None:
    add_arguments(subparsers.add_parser("calibrate", help="measure judge agreement with labels"))


def encode_scores(scores: dict[str, DeviationScore]) -> JsonValue:
    return {deviation: dict(asdict(score)) for deviation, score in scores.items()}


def verdict_of(scores: JsonValue, deviation: str) -> str:
    score = scores.get(deviation) if isinstance(scores, dict) else None
    verdict = score.get("verdict") if isinstance(score, dict) else None
    if not isinstance(verdict, str):
        raise ValueError(f"saved judgment has no verdict for {deviation}")
    return verdict


def _calibrate(args: argparse.Namespace, run: RunFn, confirm: Callable[[str], bool]) -> None:
    repo: Path = args.repo
    campaign_dir: Path = args.campaign_dir
    model: str = args.model
    cases = load_case_set(args.cases)
    commit = prompt_commit(repo, JUDGE_SOURCES)
    frozen_case_set_hash = case_set_hash(cases)
    key = hashlib.sha256(f"{model}\0{commit}\0{frozen_case_set_hash}".encode()).hexdigest()
    saved = campaign_dir / "calibration" / key
    planned: list[tuple[Path, Case, str, str]] = []
    for case in cases:
        original = case.blueprint.read_text(encoding="utf-8")
        planned.append((saved / case.id / "original.json", case, original, "not_prevented"))
        for number, deviation in enumerate(case.deviations, start=1):
            planned.append(
                (
                    saved / case.id / f"edited-{number}.json",
                    replace(case, deviations=(deviation,)),
                    apply_edits(original, case.calibration[deviation.id]),
                    "prevented",
                )
            )
    planned_paths = [path for path, *_ in planned]
    log = CallLog(sum(_pending(path) for path in planned_paths), confirm, planned_paths)
    agreed = labels = incomplete = 0
    for path, case, blueprint, label in planned:
        scores = log.fetch(
            path,
            lambda case=case, blueprint=blueprint: deviation_call(
                case, blueprint, model, run, source_repo=repo
            ),
            encode_scores,
            keep_incomplete=True,
            retry_incomplete=True,
        )
        if scores is None:
            incomplete += 1
            continue
        for deviation in case.deviations:
            labels += 1
            agreed += verdict_of(scores, deviation.id) == label
    if incomplete:
        raise CampaignStop(f"{incomplete} judge calls are incomplete; run calibrate again")
    agreement = agreed / labels
    write_json(
        campaign_dir / CALIBRATION,
        {
            "model": model,
            "judge_prompt_commit": commit,
            "case_set_hash": frozen_case_set_hash,
            "agreement": agreement,
        },
    )
    print(f"agreement: {agreement:.3f} ({agreed}/{labels})")


def run(args: argparse.Namespace, run: RunFn, confirm: Callable[[str], bool]) -> int:
    try:
        _calibrate(args, run, confirm)
    except (CampaignStop, CaseSetError, ToolError, OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0

"""Write, run and retain the phase tour before the review."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from orchestra.conductor.landing.tour_media import TourManifest, read_tour_media
from orchestra.conductor.verification.review.tour_evidence import (
    TOUR_SCRIPT_PATH,
    TourEvidenceError,
    capture_tour,
    reviewed_tour,
)
from orchestra.config.project_config import ProjectConfig, is_string_mapping, load_project_config
from orchestra.score.planning.blueprint import TourSpec
from orchestra.stage.deliver.context import JobFailed, Run, require
from orchestra.stage.deliver.routing import JobRoute
from orchestra.tools.git import Git

_UI_DEFECT = re.compile(r"^UI-DEFECT `([a-z0-9][a-z0-9_-]*)`:[ \t]*(\S.*)$")
_SCRIPT_META = "tour-script.json"
_DEFECTS = "tour-defects.json"


def _signature(spec: TourSpec) -> str:
    data = [{"id": item.id, "sentence": item.sentence, "new": item.new} for item in spec.scenarios]
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _read_object(path: Path) -> dict[str, object]:
    if not path.exists():
        return {}
    try:
        value: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise TourEvidenceError(f"cannot read tour state {path}: {error}") from error
    if not is_string_mapping(value):
        raise TourEvidenceError(f"cannot read tour state {path}: not a JSON object")
    return dict(value)


def _write_object(path: Path, data: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")


def script_ready(log_dir: Path, worktree: Path, spec: TourSpec) -> bool:
    """True when the retained script exists for the current scenarios."""
    script = worktree / TOUR_SCRIPT_PATH
    if not script.is_file():
        return False
    meta = _read_object(log_dir / _SCRIPT_META)
    return meta.get("signature") == _signature(spec)


def _remember_script(log_dir: Path, worktree: Path, spec: TourSpec) -> None:
    if (worktree / TOUR_SCRIPT_PATH).is_file():
        _write_object(log_dir / _SCRIPT_META, {"signature": _signature(spec)})


def reported_defects(log_dir: Path, head: str) -> dict[str, str]:
    path = log_dir / _DEFECTS
    stored = _read_object(path).get(head)
    if stored is None:
        return {}
    if not is_string_mapping(stored):
        raise TourEvidenceError(f"cannot read tour state {path}: {head} is not a JSON object")
    defects = {key: item for key, item in stored.items() if isinstance(item, str)}
    if len(defects) != len(stored):
        raise TourEvidenceError(f"cannot read tour state {path}: {head} holds a non-text defect")
    return defects


def _save_defects(log_dir: Path, head: str, defects: dict[str, str]) -> None:
    _write_object(log_dir / _DEFECTS, {head: dict(defects)})


def _parse_ui_defect(text: str) -> tuple[str, str] | None:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return None
    found = _UI_DEFECT.fullmatch(lines[-1])
    if found is None:
        return None
    return found[1], found[2]


def _diff_command(worktree: Path, base: str, head: str) -> str:
    fork = Git(worktree).merge_base(base, head)
    return f"git diff {fork}..{head}"


def _guide(worktree: Path, line: str) -> str:
    path = worktree / line
    try:
        return path.read_text(encoding="utf-8")
    except OSError as error:
        raise JobFailed(f"tour guide cannot be read: {line}: {error}") from error


def _prompt(
    run: Run,
    head: str,
    spec: TourSpec,
    config: ProjectConfig,
    *,
    error: TourEvidenceError | None = None,
) -> str:
    place = run.ready.place
    tour = config.review.tour
    if tour is None:
        raise JobFailed("review.tour is required for tour scenarios")
    guide = _guide(place.worktree, tour.guide)
    scenarios = "\n".join(
        f"- `{item.id}`: {item.sentence}{' (new screen)' if item.new else ''}"
        for item in spec.scenarios
    )
    lines = [
        "# Tour script",
        "",
        f"Work only in `{place.worktree}`.",
        "",
        "Write the Playwright tour script at "
        f"`{TOUR_SCRIPT_PATH}`. This path is inside git-ignored `.suite/`.",
        "All other working tree changes are refused.",
        "",
        "## Scenarios",
        "",
        scenarios,
        "",
        "## Phase diff",
        "",
        f"Run `{_diff_command(place.worktree, place.base, head)}` to read the phase diff.",
        "",
        f"## Guide: `{tour.guide}`",
        "",
        guide.strip(),
        "",
        "## Script path",
        "",
        f"`{TOUR_SCRIPT_PATH}`",
    ]
    if error is not None:
        lines += [
            "",
            "## Tour run error",
            "",
            str(error),
        ]
        if error.screenshots:
            shots = ", ".join(f"`{path}`" for path in error.screenshots)
            lines += ["", f"Failure screenshot: {shots}"]
        lines += [
            "",
            "Run the tour command to test the script. Correct the script, or, when the script "
            "is right and the UI is broken, end your reply with a line of the form "
            "UI-DEFECT `<scenario-id>`: <what is broken>.",
        ]
    else:
        lines += [
            "",
            "Run the tour command to test the script. If the script is right and the UI is "
            "broken, end your reply with a line of the form "
            "UI-DEFECT `<scenario-id>`: <what is broken>.",
        ]
    return "\n".join(lines) + "\n"


def _tour_route(run: Run) -> JobRoute:
    settings = load_project_config(run.ready.place.worktree).review.visual
    tag = settings.runner_tag if settings is not None else None
    if tag is None:
        return run.role_route("tour")
    route = run.role_route("tour", frozenset({tag}))
    if not run.can_serve(route):
        raise JobFailed(
            f"tour review needs a runner with the tag {tag!r}, and no configured runner has it"
        )
    return route


def _run_job(run: Run, name: str, prompt: str) -> str:
    place = run.ready.place
    route = _tour_route(run)
    with run.job_group(f"tour {name}", [place.worktree]):
        result = run.job("tour", name, prompt, place.worktree, route=route)
        confirmed = require("tour", name, result)
    return confirmed.final_text


def _failures(error: TourEvidenceError) -> tuple[str, ...]:
    if error.failed_scenarios:
        return error.failed_scenarios
    return (error.scenario,) if error.scenario is not None else ()


def _invalid_defect_error(
    identifier: str,
    base: TourEvidenceError | None = None,
) -> TourEvidenceError:
    message = f"tour job reported UI-DEFECT for scenario {identifier!r}, which did not fail at HEAD"
    if base is None:
        return TourEvidenceError(message, scenario=identifier)
    failures = _failures(base)
    scenario = base.scenario or (failures[0] if failures else identifier)
    return TourEvidenceError(
        f"{base}; {message}",
        scenario=scenario,
        failed_scenarios=base.failed_scenarios,
        screenshot=base.screenshot,
        screenshots=base.screenshots,
    )


def ensure_tour_evidence(run: Run, head: str, spec: TourSpec) -> tuple[TourManifest, bool]:
    """Retain and run the tour at `head`; return the manifest and whether a review covers it."""
    tree = run.ready.place.worktree
    log_dir = run.progress.directory
    config = load_project_config(tree)
    if config.review.tour is None:
        raise JobFailed(
            f"tour review at {head[:12]}: UI scenarios need [review.tour] in orchestra.toml"
        )
    try:
        reviewed = reviewed_tour(log_dir, head)
        existing = read_tour_media(log_dir, head) if reviewed is not None else None
    except ValueError as error:
        raise TourEvidenceError(f"cannot read retained tour evidence: {error}") from error
    if existing is not None and existing.digest == reviewed and script_ready(log_dir, tree, spec):
        return existing, True
    script = tree / TOUR_SCRIPT_PATH
    pending: tuple[str, str] | None = None
    if not script_ready(log_dir, tree, spec):
        run.progress.event(f"review: writing the tour script at {head[:12]}")
        reply = _run_job(run, run.phase, _prompt(run, head, spec, config))
        _remember_script(log_dir, tree, spec)
        pending = _parse_ui_defect(reply)
    reported = reported_defects(log_dir, head)
    attempts: dict[str | None, int] = {}
    fix_number = 0
    pending_failure: tuple[TourEvidenceError, str | None, tuple[str, ...]] | None = None
    while True:
        if pending_failure is None:
            try:
                manifest = capture_tour(
                    tree,
                    base=run.ready.place.base,
                    log_dir=log_dir,
                    spec=spec,
                    config=config,
                    script=script,
                    ui_defects=tuple(sorted(reported)),
                )
            except TourEvidenceError as error:
                actual = _failures(error)
                if pending is not None:
                    identifier, text = pending
                    pending = None
                    if identifier in actual:
                        reported[identifier] = text
                        _save_defects(log_dir, head, reported)
                        continue
                    error = _invalid_defect_error(identifier, error)
                key = actual[0] if actual else None
                pending_failure = (error, key, actual)
            else:
                if pending is None:
                    return manifest, reviewed == manifest.digest
                identifier, _text = pending
                pending = None
                pending_failure = (_invalid_defect_error(identifier), identifier, ())
        error, key, actual = pending_failure
        used = attempts.get(key, 0)
        if used >= run.settings.fix_retries:
            raise error
        attempts[key] = used + 1
        fix_number += 1
        run.progress.event(f"review: tour failed at {head[:12]}: {error}")
        reply = _run_job(
            run,
            f"{run.phase}-fix-{fix_number}",
            _prompt(run, head, spec, config, error=error),
        )
        _remember_script(log_dir, tree, spec)
        pending_failure = None
        defect = _parse_ui_defect(reply)
        if defect is not None:
            identifier, text = defect
            if identifier in actual:
                reported[identifier] = text
                _save_defects(log_dir, head, reported)
            else:
                pending_failure = (_invalid_defect_error(identifier, error), key, actual)

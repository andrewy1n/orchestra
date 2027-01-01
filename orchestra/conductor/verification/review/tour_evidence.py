"""Capture, retain, and seal paired tour observations."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import Literal, TypeGuard

from PIL import Image

from orchestra.canon.job import JOB_ENV
from orchestra.canon.project import CANON_STORE_ENV
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.workspace import ORCHESTRA_STORE_ENV
from orchestra.conductor.landing.tour_media import (
    TourImage,
    TourManifest,
    TourScenario,
    read_tour_media,
)
from orchestra.conductor.verification.review.visual_evidence import prepare_base_capture
from orchestra.config.project_config import ProjectConfig, is_string_mapping
from orchestra.score.planning.blueprint import TourSpec
from orchestra.tools import CliTool, Git
from orchestra.tools.cli_tool import ProcessLock
from orchestra.tools.errors import OrchestraError

_WIDTHS = (390, 1280)
_SCENARIO_ID = re.compile(r"[a-z0-9][a-z0-9_-]*")
_WIDTH_SUFFIX = re.compile(r"^(?P<stem>.+?)[-_](?P<width>390|1280)$")
TOUR_SCRIPT_PATH = ".suite/tour/script.ts"
_REVIEW = "tour-review.json"


class TourEvidenceError(OrchestraError, ValueError):
    """The tour run or its retained evidence cannot be used."""

    def __init__(
        self,
        message: str,
        *,
        scenario: str | None = None,
        failed_scenarios: tuple[str, ...] = (),
        screenshot: Path | None = None,
        screenshots: tuple[Path, ...] = (),
    ) -> None:
        super().__init__(message)
        self.scenario = scenario
        self.failed_scenarios = failed_scenarios
        self.screenshot = screenshot
        self.screenshots = screenshots or ((screenshot,) if screenshot is not None else ())


class _Shell(CliTool):
    executable = "sh"


@dataclass(frozen=True)
class _RawImage:
    name: str
    width: int
    file: str


@dataclass(frozen=True)
class _RawScenario:
    id: str
    result: Literal["passed", "failed", "skipped"]
    error: str | None
    screenshot: str | None
    clip: str | None
    images: tuple[_RawImage, ...]
    sentence: str | None = None


def _json(data: JsonValue) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _frame(part: bytes) -> bytes:
    return len(part).to_bytes(8, "big") + part


def _list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _collections(
    value: object,
) -> TypeGuard[list[object] | tuple[object, ...] | set[object] | frozenset[object]]:
    return isinstance(value, (list, tuple, set, frozenset))


def _collect_strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value] if value else []
    if is_string_mapping(value):
        return [key for key in value if key]
    if _collections(value):
        found: list[str] = []
        for item in value:
            found.extend(_collect_strings(item))
        return found
    return []


def _safe_component(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip(".-")
    return cleaned or "item"


def _defect_ids(
    values: Sequence[object],
) -> set[str]:
    found: set[str] = set()
    for value in values:
        found.update(_collect_strings(value))
    return found


def _run_command(
    head: Path,
    config: ProjectConfig,
    tree: Path,
    revision: str,
    script: Path,
    out: Path,
    timeout: float,
) -> None:
    tour = config.review.tour
    if tour is None:
        raise TourEvidenceError("review.tour is required to capture a tour")
    cwd = head / (tour.cwd or ".")
    with TemporaryDirectory() as directory:
        store = Path(directory) / "store"
        store.mkdir()
        env = {
            key: value
            for key, value in os.environ.items()
            if key
            not in {
                "VIRTUAL_ENV",
                "UV_PROJECT_ENVIRONMENT",
                JOB_ENV,
                ORCHESTRA_STORE_ENV,
            }
        }
        existing = env.get("PYTHONPATH")
        env["PYTHONPATH"] = f"{tree}{os.pathsep}{existing}" if existing else str(tree)
        env[CANON_STORE_ENV] = str(store)
        env.update(
            ORCHESTRA_TOUR_SCRIPT=str(script),
            ORCHESTRA_TOUR_TREE=str(tree),
            ORCHESTRA_TOUR_REVISION=revision,
            ORCHESTRA_TOUR_OUT=str(out),
        )
        attempt = _Shell(cwd, env=env, timeout=timeout).attempt_tree(["-c", tour.command], None)
        if attempt.timed_out:
            raise TourEvidenceError(f"{revision} tour command timed out after {timeout}s")
        if attempt.returncode != 0:
            detail = (attempt.stderr.strip() or attempt.stdout.strip())[-2000:]
            raise TourEvidenceError(
                f"{revision} tour command failed (exit {attempt.returncode}): {detail}"
            )


def _raw_file(out: Path, name: str, label: str) -> str:
    if "\x00" in name or "\\" in name:
        raise TourEvidenceError(f"{label} is not a valid file name: {name!r}")
    raw_path = Path(name)
    if raw_path.is_absolute():
        root = out.resolve()
        resolved = raw_path.resolve()
        if not resolved.is_relative_to(root):
            raise TourEvidenceError(f"{label} leaves the output directory: {name!r}")
        normalized = resolved.relative_to(root).as_posix()
        path = resolved
    else:
        pure = PurePosixPath(name)
        if ".." in pure.parts:
            raise TourEvidenceError(f"{label} leaves the output directory: {name!r}")
        normalized = pure.as_posix()
        path = out / normalized
    if not path.is_file():
        raise TourEvidenceError(f"{label} is missing: {name}")
    if path.stat().st_size == 0:
        raise TourEvidenceError(f"{label} is empty: {name}")
    return normalized


def _raw_width(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value in _WIDTHS:
        return value
    if isinstance(value, str) and value.isdigit() and int(value) in _WIDTHS:
        return int(value)
    return None


def _width_from_file(out: Path, name: str) -> int | None:
    match = re.search(r"(?:^|[-_])(390|1280)(?:[-_]|\.)", name, re.IGNORECASE)
    if match is not None:
        return int(match.group(1))
    path = out / name
    with closing(Image.open(path, formats=("PNG",))) as image:
        if image.width in _WIDTHS:
            return image.width
        if image.size[1] in _WIDTHS and image.width not in _WIDTHS:
            return image.size[1]
    return None


def _image_name(name: str, scenario_id: str, width: int | None) -> str:
    stem = re.sub(r"\.png$", "", name, flags=re.IGNORECASE)
    if scenario_id and stem.startswith(scenario_id):
        stem = stem[len(scenario_id) :].lstrip("-_")
    tokens = [token for token in re.split(r"[-_]+", stem) if token]
    if width is not None:
        tokens = [token for token in tokens if token != str(width)]
    while tokens and tokens[-1].lower() in {"before", "after"}:
        tokens.pop()
    return "-".join(tokens) or "default"


def _image_object(item: object, scenario_id: str, out: Path, label: str) -> list[_RawImage]:
    if not is_string_mapping(item):
        raise TourEvidenceError(f"{label} must be an image object")
    mapping: Mapping[str, object] = item
    width_files: dict[int, str] = {}
    for key, value in mapping.items():
        width_key = _raw_width(key)
        if width_key is not None and isinstance(value, str):
            width_files[width_key] = value
    if width_files and not any(
        key in mapping for key in ("file", "path", "filename", "image", "after", "before")
    ):
        name_value = mapping.get("name") or mapping.get("screen") or mapping.get("label")
        name = name_value if isinstance(name_value, str) and name_value else None
        found: list[_RawImage] = []
        for width, value in width_files.items():
            file_name = _raw_file(out, value, label)
            found.append(
                _RawImage(name or _image_name(file_name, scenario_id, width), width, file_name)
            )
        return found
    raw_file = None
    for key in ("file", "path", "filename", "image", "after", "before"):
        value = mapping.get(key)
        if isinstance(value, str) and value:
            raw_file = value
            break
    if raw_file is None:
        raise TourEvidenceError(f"{label} requires a file name")
    name_value = mapping.get("name") or mapping.get("screen") or mapping.get("label")
    name = name_value if isinstance(name_value, str) and name_value else None
    width = _raw_width(mapping.get("width"))
    if width is None:
        width = _raw_width(mapping.get("viewport"))
    file_name = _raw_file(out, raw_file, label)
    if width is None:
        width = _width_from_file(out, file_name)
    if width is None:
        raise TourEvidenceError(f"{label} has no 390 or 1280 width")
    if name is None:
        name = _image_name(file_name, scenario_id, width)
    return [_RawImage(name, width, file_name)]


def _raw_images(value: object, scenario_id: str, out: Path, label: str) -> list[_RawImage]:
    if value is None:
        return []
    if is_string_mapping(value):
        mapping: Mapping[str, object] = value
        if any(key in mapping for key in ("file", "path", "filename", "image")):
            return _image_object(mapping, scenario_id, out, label)
        if any(key in mapping for key in ("files", "widths", "images")):
            inner = mapping.get("files") or mapping.get("widths") or mapping.get("images")
            name = mapping.get("name") or mapping.get("screen") or mapping.get("label")
            found = _raw_images(inner, scenario_id, out, label)
            if isinstance(name, str) and name:
                return [_RawImage(name, item.width, item.file) for item in found]
            return found
        found: list[_RawImage] = []
        for key, item in mapping.items():
            key_width = _raw_width(key)
            if key_width is not None:
                if isinstance(item, str):
                    file_name = _raw_file(out, item, label)
                    name = _image_name(file_name, scenario_id, key_width)
                    found.append(_RawImage(name, key_width, file_name))
                else:
                    inner_items = _raw_images(item, scenario_id, out, label)
                    found.extend(
                        _RawImage(entry.name, key_width, entry.file) for entry in inner_items
                    )
                continue
            if isinstance(item, str):
                file_name = _raw_file(out, item, label)
                width = _raw_width(mapping.get("width")) or _width_from_file(out, file_name)
                if width is None:
                    raise TourEvidenceError(f"{label} has no 390 or 1280 width")
                found.append(_RawImage(key, width, file_name))
            elif is_string_mapping(item) or _list(item):
                inner_items = _raw_images(item, scenario_id, out, label)
                found.extend(_RawImage(key, entry.width, entry.file) for entry in inner_items)
            else:
                raise TourEvidenceError(f"{label} image entry is invalid")
        return found
    if _list(value):
        found = []
        for index, item in enumerate(value):
            item_label = f"{label}[{index}]"
            if isinstance(item, str):
                file_name = _raw_file(out, item, item_label)
                width = _width_from_file(out, file_name)
                if width is None:
                    raise TourEvidenceError(f"{item_label} has no 390 or 1280 width")
                name = _image_name(file_name, scenario_id, width)
                found.append(_RawImage(name, width, file_name))
            elif is_string_mapping(item):
                mapping = item
                if any(key in mapping for key in ("files", "widths", "images")):
                    inner = mapping.get("files") or mapping.get("widths") or mapping.get("images")
                    name_value = mapping.get("name") or mapping.get("screen")
                    name = name_value if isinstance(name_value, str) and name_value else None
                    inner_items = _raw_images(inner, scenario_id, out, item_label)
                    if name is not None:
                        found.extend(
                            _RawImage(name, entry.width, entry.file) for entry in inner_items
                        )
                    else:
                        found.extend(inner_items)
                else:
                    found.extend(_image_object(mapping, scenario_id, out, item_label))
            else:
                raise TourEvidenceError(f"{item_label} must be a file name or image object")
        return found
    raise TourEvidenceError(f"{label} must be a list or object")


def _result_text(entry: Mapping[str, object]) -> Literal["passed", "failed", "skipped"] | None:
    value = entry.get("result")
    if value is None:
        value = entry.get("status")
    if value is None:
        value = entry.get("outcome")
    if isinstance(value, bool):
        return "passed" if value else "failed"
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"passed", "pass", "ok", "success", "complete", "completed"}:
            return "passed"
        if lowered in {"failed", "fail", "failure", "error", "ui-defect", "ui_defect"}:
            return "failed"
        if lowered in {"skipped", "skip"}:
            return "skipped"
        raise TourEvidenceError(f"tour manifest has unknown scenario result {value!r}")
    if value is not None:
        raise TourEvidenceError("tour manifest scenario result must be a string or boolean")
    if "ok" in entry and isinstance(entry["ok"], bool):
        return "passed" if entry["ok"] else "failed"
    return None


def _raw_scenario(
    raw: Mapping[str, object],
    fallback_id: str | None,
    out: Path,
    top_images: list[_RawImage],
) -> _RawScenario:
    identifier = raw.get("id") or raw.get("scenario") or fallback_id
    if not isinstance(identifier, str) or not identifier:
        raise TourEvidenceError("tour manifest scenario requires an id")
    result = _result_text(raw)
    error_value = raw.get("error") or raw.get("message") or raw.get("reason")
    error = error_value if isinstance(error_value, str) and error_value else None
    screenshot_value = (
        raw.get("screenshot") or raw.get("failure_screenshot") or raw.get("failure_image")
    )
    failure_candidate = raw.get("failure")
    if screenshot_value is None and isinstance(failure_candidate, str):
        if failure_candidate.lower().endswith(".png"):
            screenshot_value = failure_candidate
        elif error is None:
            error = failure_candidate
    screenshot = None
    if screenshot_value is not None:
        if not isinstance(screenshot_value, str) or not screenshot_value:
            raise TourEvidenceError(f"tour manifest scenario {identifier!r} screenshot is invalid")
        screenshot = screenshot_value
    if result is None:
        result = "failed" if error is not None else "passed"
    clip_value = raw.get("clip") or raw.get("video") or raw.get("clip_file")
    if is_string_mapping(clip_value):
        clip_value = clip_value.get("file") or clip_value.get("path")
    clip = None
    if clip_value is not None:
        if not isinstance(clip_value, str) or not clip_value:
            raise TourEvidenceError(f"tour manifest scenario {identifier!r} clip is invalid")
        clip = clip_value
    images_value = raw.get("images")
    if images_value is None:
        images_value = raw.get("screens")
    if images_value is None:
        images_value = raw.get("shots")
    images: list[_RawImage] = []
    if images_value is None:
        if result != "skipped":
            for path in sorted(out.glob(f"{identifier}-*.png")):
                if "failure" in path.name:
                    continue
                width = _width_from_file(out, path.name)
                if width is None:
                    continue
                images.append(
                    _RawImage(_image_name(path.name, identifier, width), width, path.name)
                )
    else:
        images = _raw_images(images_value, identifier, out, f"tour scenario {identifier!r} images")
    images.extend(top_images)
    seen: set[tuple[str, int]] = set()
    unique: list[_RawImage] = []
    for image in images:
        key = (image.name, image.width)
        if key in seen:
            raise TourEvidenceError(
                f"tour manifest scenario {identifier!r} has duplicate image {image.name!r} at {image.width}"
            )
        seen.add(key)
        unique.append(image)
    sentence_value = raw.get("sentence") or raw.get("summary") or raw.get("title")
    sentence = sentence_value if isinstance(sentence_value, str) and sentence_value else None
    return _RawScenario(identifier, result, error, screenshot, clip, tuple(unique), sentence)


def _read_raw_run(out: Path, revision: str) -> dict[str, _RawScenario]:
    manifest = next(
        (
            out / name
            for name in ("manifest.json", "tour.json", "result.json")
            if (out / name).is_file()
        ),
        None,
    )
    if manifest is None:
        raise TourEvidenceError(f"{revision} tour manifest is missing: {out / 'manifest.json'}")
    try:
        data: JsonValue = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as error:
        raise TourEvidenceError(f"{revision} tour manifest is invalid: {error}") from error
    scenarios_value: object
    top_clips: Mapping[str, object] = {}
    top_images_by_id: dict[str, list[_RawImage]] = {}
    top_flat_images: list[_RawImage] = []
    if _list(data):
        scenarios_value = data
    elif is_string_mapping(data):
        mapping: Mapping[str, object] = data
        clips_value = mapping.get("clips")
        if is_string_mapping(clips_value):
            top_clips = clips_value
        top_images = mapping.get("images")
        if _list(top_images):
            for index, item in enumerate(top_images):
                if is_string_mapping(item):
                    scenario_value = item.get("scenario") or item.get("scenario_id")
                    entry_id = scenario_value if isinstance(scenario_value, str) else None
                    parsed = _raw_images([item], entry_id or "", out, f"tour images[{index}]")
                    if entry_id is not None:
                        top_images_by_id.setdefault(entry_id, []).extend(parsed)
                    else:
                        top_flat_images.extend(parsed)
        elif is_string_mapping(top_images):
            for key, item in top_images.items():
                top_images_by_id.setdefault(key, []).extend(
                    _raw_images(item, key, out, f"tour images.{key}")
                )
        scenarios_value = (
            mapping.get("scenarios") if "scenarios" in mapping else mapping.get("results")
        )
        if scenarios_value is None:
            scenarios_value = mapping
    else:
        raise TourEvidenceError(f"{revision} tour manifest must be a JSON object or list")
    entries: list[tuple[str | None, object]]
    if _list(scenarios_value):
        entries = [(None, item) for item in scenarios_value]
    elif is_string_mapping(scenarios_value):
        entries = [(str(key), value) for key, value in scenarios_value.items()]
    else:
        raise TourEvidenceError(f"{revision} tour manifest scenarios must be a list or object")
    parsed_scenarios: dict[str, _RawScenario] = {}
    for fallback_id, item in entries:
        if not is_string_mapping(item):
            raise TourEvidenceError(f"{revision} tour manifest scenario must be an object")
        entry: dict[str, object] = dict(item)
        if (
            "clip" not in entry
            and "video" not in entry
            and isinstance(fallback_id, str)
            and fallback_id in top_clips
        ):
            entry["clip"] = top_clips[fallback_id]
        identifier = entry.get("id") or entry.get("scenario") or fallback_id
        extra_images = top_images_by_id.get(identifier, []) if isinstance(identifier, str) else []
        scenario = _raw_scenario(entry, fallback_id, out, [*top_flat_images, *extra_images])
        if scenario.id in parsed_scenarios:
            raise TourEvidenceError(
                f"{revision} tour manifest has duplicate scenario ID {scenario.id!r}"
            )
        parsed_scenarios[scenario.id] = scenario
    return parsed_scenarios


def _require_raw(
    scenarios: Mapping[str, _RawScenario],
    expected: Sequence[str],
    revision: str,
) -> None:
    planned = set(expected)
    found = set(scenarios)
    missing = sorted(planned - found)
    if missing:
        raise TourEvidenceError(f"{revision} tour is missing scenarios: {', '.join(missing)}")
    extra = sorted(found - planned)
    if extra:
        raise TourEvidenceError(f"{revision} tour has extra scenarios: {', '.join(extra)}")


def _pixels(path: Path) -> tuple[tuple[int, int], bytes]:
    try:
        with closing(Image.open(path, formats=("PNG",))) as image:
            size = image.size
            return size, image.convert("RGBA").tobytes()
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise TourEvidenceError(f"tour image is not a valid PNG: {path.name}: {error}") from error


def _same_image(first: Path, second: Path) -> bool:
    return _pixels(first) == _pixels(second)


def _save_script(script: Path, stage: Path, source: bytes) -> str:
    name = _safe_component(script.name)
    if name == "manifest.json":
        name = "script.ts"
    (stage / name).write_bytes(source)
    return name


def _digest(
    base: str,
    script: bytes,
    scenarios: Sequence[TourScenario],
    folder: Path,
) -> str:
    digest = hashlib.sha256()
    digest.update(_frame(b"tour-v1"))
    digest.update(_frame(base.encode()))
    digest.update(_frame(script))
    for scenario in scenarios:
        meta: JsonObject = {
            "id": scenario.id,
            "sentence": scenario.sentence,
            "new": scenario.new,
            "result": scenario.result,
            "error": scenario.error,
            "before_error": scenario.before_error,
        }
        digest.update(_frame(_json(meta).encode()))
        for image in scenario.images:
            digest.update(_frame(f"{scenario.id}:{image.name}:{image.width}".encode()))
            before = (folder / image.before).read_bytes() if image.before is not None else b""
            after = (folder / image.after).read_bytes()
            digest.update(_frame(before))
            digest.update(_frame(after))
        if scenario.screenshot is not None:
            digest.update(_frame(b"failure"))
            digest.update(_frame((folder / scenario.screenshot).read_bytes()))
    return digest.hexdigest()


def capture_tour(
    worktree: Path,
    base: str,
    log_dir: Path,
    spec: TourSpec,
    config: ProjectConfig,
    script: Path | str | None = None,
    *,
    script_path: Path | str | None = None,
    ui_defects: Sequence[object] = (),
    ui_defect: str | None = None,
    defect: str | None = None,
    defects: Sequence[object] = (),
    reported_defects: Sequence[object] = (),
    reported_ui_defects: Sequence[object] = (),
    timeout: float | None = None,
) -> TourManifest:
    """Run the tour at HEAD and the merge base and retain the paired manifest."""
    try:
        worktree = Path(worktree).resolve()
        chosen = script if script is not None else script_path
        if chosen is None:
            raise TourEvidenceError("tour script is required")
        source_path = Path(chosen)
        if not source_path.is_absolute():
            source_path = worktree / source_path
        script_file = source_path.resolve()
        if not script_file.is_relative_to(worktree) or not script_file.is_file():
            raise TourEvidenceError(f"tour script must be a file inside the worktree: {chosen}")
        source = script_file.read_bytes()
        tour = config.review.tour
        if tour is None:
            raise TourEvidenceError("review.tour is required to capture a tour")
        git = Git(worktree)
        head = git.head()
        merge_base = git.merge_base(base, head)
        defects_found = _defect_ids(
            [ui_defects, ui_defect, defect, defects, reported_defects, reported_ui_defects]
        )
        planned = [item.id for item in spec.scenarios]
        if not planned:
            raise TourEvidenceError("tour spec declares no scenarios")
        if len(set(planned)) != len(planned):
            raise TourEvidenceError("tour spec has duplicate scenario IDs")
        run_timeout = tour.timeout if timeout is None else timeout
        with TemporaryDirectory() as directory:
            temporary = Path(directory)
            head_out = temporary / "head"
            head_out.mkdir()
            _run_command(worktree, config, worktree, "head", script_file, head_out, run_timeout)
            head_raw = _read_raw_run(head_out, "head")
            _require_raw(head_raw, planned, "head")
            failed_head: list[tuple[str, str, Path | None]] = []
            for scenario in spec.scenarios:
                raw = head_raw[scenario.id]
                if raw.result == "failed" and scenario.id not in defects_found:
                    detail = raw.error or "a step failed"
                    kept: Path | None = None
                    if raw.screenshot is not None:
                        kept_file = _raw_file(
                            head_out,
                            raw.screenshot,
                            f"tour scenario {scenario.id!r} screenshot",
                        )
                        failure_dir = (
                            log_dir / "tour-failures" / head / _safe_component(scenario.id)
                        )
                        failure_dir.mkdir(parents=True, exist_ok=True)
                        kept = failure_dir / Path(kept_file).name
                        shutil.copyfile(head_out / kept_file, kept)
                    failed_head.append((scenario.id, detail, kept))
            if failed_head:
                first_id, first_detail, _ = failed_head[0]
                screenshots = tuple(path for _, _, path in failed_head if path is not None)
                raise TourEvidenceError(
                    f"tour scenario {first_id!r} failed at HEAD: {first_detail}",
                    scenario=first_id,
                    failed_scenarios=tuple(identifier for identifier, _, _ in failed_head),
                    screenshot=screenshots[0] if screenshots else None,
                    screenshots=screenshots,
                )
            head_clips: dict[str, str] = {}
            head_screens: dict[str, str | None] = {}
            for scenario in spec.scenarios:
                raw = head_raw[scenario.id]
                if raw.result == "skipped":
                    raise TourEvidenceError(f"tour scenario {scenario.id!r} was skipped at HEAD")
                if raw.clip is None:
                    raise TourEvidenceError(f"tour scenario {scenario.id!r} has no clip at HEAD")
                head_clips[scenario.id] = _raw_file(
                    head_out, raw.clip, f"tour scenario {scenario.id!r} clip"
                )
                if raw.result == "failed":
                    if raw.screenshot is None:
                        raise TourEvidenceError(
                            f"tour scenario {scenario.id!r} failed without a failure screenshot"
                        )
                    head_screens[scenario.id] = _raw_file(
                        head_out, raw.screenshot, f"tour scenario {scenario.id!r} screenshot"
                    )
                else:
                    head_screens[scenario.id] = None
            base_checkout = temporary / "checkout"
            base_out = temporary / "base"
            base_out.mkdir()
            try:
                git.add_detached_worktree(base_checkout, merge_base)
                prepare_base_capture(worktree, base_checkout, config)
                _run_command(
                    worktree,
                    config,
                    base_checkout.resolve(),
                    "base",
                    script_file,
                    base_out,
                    run_timeout,
                )
                base_raw = _read_raw_run(base_out, "base")
                new_ids = {scenario.id for scenario in spec.scenarios if scenario.new}
                base_expected = [item for item in planned if item not in new_ids]
                found_base = set(base_raw) - new_ids
                missing_base = sorted(set(base_expected) - found_base)
                if missing_base:
                    raise TourEvidenceError(
                        f"base tour is missing scenarios: {', '.join(missing_base)}"
                    )
                extra_base = sorted(found_base - set(planned))
                if extra_base:
                    raise TourEvidenceError(
                        f"base tour has extra scenarios: {', '.join(extra_base)}"
                    )
            finally:
                if (base_checkout / ".git").is_file():
                    git.text("worktree", "remove", "--force", str(base_checkout))
            log_dir.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=log_dir, prefix=".tour-") as staging:
                root = Path(staging)
                folder = root / "tour" / head
                folder.mkdir(parents=True)
                script_name = _save_script(script_file, folder, source)
                scenarios: list[TourScenario] = []
                for spec_scenario in spec.scenarios:
                    identifier = spec_scenario.id
                    raw = head_raw[identifier]
                    old = None if spec_scenario.new else base_raw.get(identifier)
                    if not spec_scenario.new:
                        if old is None:
                            raise TourEvidenceError(f"base tour is missing scenario {identifier!r}")
                        if not old.images:
                            raise TourEvidenceError(
                                f"tour scenario {identifier!r} has no merge-base image"
                            )
                    before_by_key: dict[tuple[str, int], str] = {}
                    before_error: str | None = None
                    if old is not None:
                        before_error = old.error
                        for image in old.images:
                            before_by_key[(image.name, image.width)] = image.file
                    is_defect = identifier in defects_found
                    failed = raw.result == "failed"
                    if failed and not is_defect:
                        raise TourEvidenceError(
                            f"tour scenario {identifier!r} failed at HEAD: {raw.error or 'a step failed'}"
                        )
                    if not failed and not raw.images:
                        raise TourEvidenceError(f"tour scenario {identifier!r} has no HEAD image")
                    if not failed and raw.images and not spec_scenario.new:
                        comparisons: list[bool] = []
                        for image in raw.images:
                            before_name = before_by_key.get((image.name, image.width))
                            if before_name is None:
                                comparisons.append(False)
                            else:
                                comparisons.append(
                                    _same_image(
                                        head_out / image.file,
                                        base_out / before_name,
                                    )
                                )
                        if comparisons and all(comparisons):
                            raise TourEvidenceError(
                                f"tour scenario {identifier!r} has identical before and after images"
                            )
                    clip_name = f"{_safe_component(identifier)}.webm"
                    shutil.copyfile(head_out / head_clips[identifier], folder / clip_name)
                    screenshot_name: str | None = None
                    head_screenshot = head_screens[identifier]
                    if failed and head_screenshot is not None:
                        screenshot_name = f"{_safe_component(identifier)}-failure.png"
                        shutil.copyfile(head_out / head_screenshot, folder / screenshot_name)
                    retained_images: list[TourImage] = []
                    ordered_head = sorted(raw.images, key=lambda image: (image.name, image.width))
                    for image in ordered_head:
                        base_name = (
                            f"{_safe_component(identifier)}-"
                            f"{_safe_component(image.name)}-{image.width}"
                        )
                        after_name = f"{base_name}.png"
                        shutil.copyfile(head_out / image.file, folder / after_name)
                        before_retained: str | None = None
                        if not spec_scenario.new:
                            old_file = before_by_key.get((image.name, image.width))
                            if old_file is not None:
                                before_retained = f"{base_name}-before.png"
                                shutil.copyfile(
                                    base_out / old_file,
                                    folder / before_retained,
                                )
                        retained_images.append(
                            TourImage(
                                name=image.name,
                                width=image.width,
                                before=before_retained,
                                after=after_name,
                            )
                        )
                    scenarios.append(
                        TourScenario(
                            id=identifier,
                            sentence=spec_scenario.sentence,
                            new=spec_scenario.new,
                            result="failed" if failed else "passed",
                            error=raw.error if failed else None,
                            screenshot=screenshot_name,
                            clip=clip_name,
                            images=tuple(retained_images),
                            before_error=None if spec_scenario.new else before_error,
                        )
                    )
                digest = _digest(merge_base, source, scenarios, folder)
                manifest_data: JsonObject = {
                    "revision": head,
                    "base": merge_base,
                    "digest": digest,
                    "script": script_name,
                    "scenarios": [
                        {
                            "id": scenario.id,
                            "sentence": scenario.sentence,
                            "new": scenario.new,
                            "result": scenario.result,
                            "error": scenario.error,
                            "screenshot": scenario.screenshot,
                            "clip": scenario.clip,
                            "before_error": scenario.before_error,
                            "base_error": scenario.before_error,
                            "images": [
                                {
                                    "name": image.name,
                                    "width": image.width,
                                    "before": image.before,
                                    "after": image.after,
                                }
                                for image in scenario.images
                            ],
                        }
                        for scenario in scenarios
                    ],
                }
                (folder / "manifest.json").write_text(_json(manifest_data), encoding="utf-8")
                try:
                    written = read_tour_media(root, head)
                except ValueError as error:
                    raise TourEvidenceError(
                        f"invalid tour manifest after write: {error}"
                    ) from error
                if written is None:
                    raise TourEvidenceError("tour manifest was not written")
                destination = log_dir / "tour" / head
                for path in (destination.parent, destination, destination / "manifest.json"):
                    if path.is_symlink():
                        raise TourEvidenceError(f"tour path must not be a symlink: {path}")
                destination.parent.mkdir(parents=True, exist_ok=True)
                if destination.exists():
                    shutil.rmtree(destination)
                (folder).rename(destination)
            return _require_manifest(log_dir, head)
    except TourEvidenceError:
        raise
    except (OSError, OrchestraError, ValueError, RuntimeError) as error:
        raise TourEvidenceError(f"cannot capture tour evidence: {error}") from error


def _require_manifest(log_dir: Path, revision: str) -> TourManifest:
    manifest = read_tour_media(log_dir, revision)
    if manifest is None:
        raise TourEvidenceError(f"missing tour manifest for {revision}")
    return manifest


def _atomic_write(path: Path, data: JsonValue) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as directory:
        staged = Path(directory) / path.name
        staged.write_text(_json(data), encoding="utf-8")
        staged.replace(path)


def _review_digests(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        data: JsonValue = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise TourEvidenceError(f"cannot read reviewed tour: {error}") from error
    if not isinstance(data, dict):
        raise TourEvidenceError("tour review must be an object keyed by revision")
    digests: dict[str, str] = {}
    for revision, digest in data.items():
        if not isinstance(digest, str) or not digest:
            raise TourEvidenceError(f"invalid reviewed tour digest for {revision}")
        digests[revision] = digest
    return digests


def record_reviewed_tour(log_dir: Path, revision: str, digest: str | None) -> None:
    """Record the reviewed tour digest, or clear the entry for this revision."""
    path = log_dir / _REVIEW
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        with ProcessLock.open(log_dir) as lock:
            lock.acquire()
            digests = _review_digests(path)
            if digest is None:
                digests.pop(revision, None)
            elif not digest:
                raise TourEvidenceError("reviewed tour digest is empty")
            else:
                digests[revision] = digest
            _atomic_write(path, dict(digests))
    except (OSError, ValueError) as error:
        raise TourEvidenceError(f"cannot record reviewed tour: {error}") from error


def reviewed_tour(log_dir: Path, revision: str) -> str | None:
    try:
        return _review_digests(log_dir / _REVIEW).get(revision)
    except (OSError, ValueError) as error:
        raise TourEvidenceError(f"cannot read reviewed tour: {error}") from error


def verify_tour_seal(log_dir: Path, reviewed: str) -> None:
    try:
        manifest = _require_manifest(log_dir, reviewed)
    except (OSError, ValueError, RecursionError) as error:
        raise TourEvidenceError(f"cannot verify tour seal: {error}") from error
    if not manifest.digest or manifest.digest != reviewed_tour(log_dir, reviewed):
        raise TourEvidenceError(f"tour digest does not match the review of {reviewed}")

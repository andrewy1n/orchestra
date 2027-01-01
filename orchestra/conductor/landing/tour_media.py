"""Read and validate a retained tour manifest for one revision."""

from __future__ import annotations

import json
import re
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from PIL import Image

from orchestra.canon.types import JsonObject, JsonValue

TourResult = Literal["passed", "failed"]
_REVISION = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
_SCENARIO_ID = re.compile(r"[a-z0-9][a-z0-9_-]*")
_MAX_SCENARIOS = 6
_WIDTHS = (390, 1280)


@dataclass(frozen=True)
class TourImage:
    name: str
    width: int
    before: str | None
    after: str

    @property
    def before_path(self) -> str | None:
        return self.before

    @property
    def after_path(self) -> str:
        return self.after

    @property
    def before_image(self) -> str | None:
        return self.before

    @property
    def after_image(self) -> str:
        return self.after

    @property
    def head(self) -> str:
        return self.after

    @property
    def base(self) -> str | None:
        return self.before


@dataclass(frozen=True)
class TourScenario:
    id: str
    sentence: str
    new: bool
    result: TourResult
    error: str | None
    screenshot: str | None
    clip: str
    images: tuple[TourImage, ...]
    before_error: str | None = None

    @property
    def passed(self) -> bool:
        return self.result == "passed"

    @property
    def failed(self) -> bool:
        return self.result == "failed"

    @property
    def ok(self) -> bool:
        return self.result == "passed"

    @property
    def failure_screenshot(self) -> str | None:
        return self.screenshot

    @property
    def status(self) -> TourResult:
        return self.result

    @property
    def base_error(self) -> str | None:
        return self.before_error

    @property
    def before_images(self) -> tuple[str, ...]:
        return tuple(image.before for image in self.images if image.before is not None)

    @property
    def after_images(self) -> tuple[str, ...]:
        return tuple(image.after for image in self.images)

    def image(self, name: str, width: int) -> TourImage | None:
        for image in self.images:
            if image.name == name and image.width == width:
                return image
        return None


@dataclass(frozen=True)
class TourManifest:
    revision: str
    base: str
    digest: str
    script: str
    scenarios: tuple[TourScenario, ...]
    root: Path | None = None

    @property
    def head(self) -> str:
        return self.revision

    @property
    def script_path(self) -> str:
        return self.script

    def scenario(self, identifier: str) -> TourScenario:
        for scenario in self.scenarios:
            if scenario.id == identifier:
                return scenario
        raise KeyError(identifier)


def read_tour_media(deliver_dir: Path, revision: str) -> TourManifest | None:
    """Return the typed tour manifest, None when absent, or raise ValueError."""
    if not _REVISION.fullmatch(revision):
        raise ValueError(f"invalid tour revision {revision!r}")
    tour = deliver_dir / "tour"
    head = tour / revision
    manifest = head / "manifest.json"
    _refuse_symlink(tour, "tour/")
    _refuse_symlink(head, f"{revision}/")
    _refuse_symlink(manifest, "manifest.json")
    if not manifest.is_file():
        return None
    try:
        raw = manifest.read_text(encoding="utf-8")
        data: JsonValue = json.loads(raw)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"malformed tour manifest: {error}") from error
    return _manifest(data, revision, head)


read_tour_manifest = read_tour_media


def _refuse_symlink(path: Path, label: str) -> None:
    try:
        linked = path.is_symlink()
    except OSError as error:
        raise ValueError(f"cannot read tour path {label}: {error}") from error
    if linked:
        raise ValueError(f"tour path {label} must not be a symlink")


def _object(value: JsonValue | None, label: str) -> JsonObject:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value


def _list(value: JsonValue | None, label: str) -> list[JsonValue]:
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a list")
    return value


def _text(mapping: JsonObject, field: str, label: str) -> str:
    value = mapping.get(field)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label}.{field} must be a non-empty string")
    return value


def _optional_text(mapping: JsonObject, field: str, label: str) -> str | None:
    value = mapping.get(field)
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label}.{field} must be a non-empty string or null")
    return value


def _path_in(directory: Path, name: str, label: str) -> Path:
    pure = PurePosixPath(name)
    if (
        not name
        or "\\" in name
        or "\x00" in name
        or pure.is_absolute()
        or ".." in pure.parts
        or pure.as_posix() != name
    ):
        raise ValueError(f"{label} must be a relative path inside the tour directory: {name!r}")
    path = directory / name
    _refuse_symlink(path, name)
    if not path.is_file():
        raise ValueError(f"{label} is missing: {name}")
    if path.stat().st_size == 0:
        raise ValueError(f"{label} is empty: {name}")
    return path


def _image_file(directory: Path, name: str, width: int, label: str) -> None:
    path = _path_in(directory, name, label)
    try:
        with closing(Image.open(path, formats=("PNG",))) as image:
            if image.width != width:
                raise ValueError(f"{label} has width {image.width}, expected {width}: {name}")
            if image.height <= 0:
                raise ValueError(f"{label} has no pixels: {name}")
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        if isinstance(error, ValueError) and str(error).startswith(label):
            raise
        raise ValueError(f"{label} is not a valid PNG: {name}") from error


def _manifest(data: JsonValue, revision: str, head: Path) -> TourManifest:
    mapping = _object(data, "tour manifest")
    stored = _text(mapping, "revision", "tour manifest")
    if stored != revision:
        raise ValueError("tour manifest revision does not match the requested revision")
    base = _text(mapping, "base", "tour manifest")
    digest = _text(mapping, "digest", "tour manifest")
    script = _text(mapping, "script", "tour manifest")
    _path_in(head, script, "tour manifest script")
    scenarios = _list(mapping.get("scenarios"), "tour manifest scenarios")
    if not 1 <= len(scenarios) <= _MAX_SCENARIOS:
        raise ValueError(f"tour manifest requires 1 to {_MAX_SCENARIOS} scenarios")
    parsed: list[TourScenario] = []
    seen: set[str] = set()
    for index, item in enumerate(scenarios):
        scenario = _scenario(item, index, head)
        if scenario.id in seen:
            raise ValueError(f"tour manifest has duplicate scenario ID {scenario.id!r}")
        seen.add(scenario.id)
        parsed.append(scenario)
    return TourManifest(
        revision=stored,
        base=base,
        digest=digest,
        script=script,
        scenarios=tuple(parsed),
        root=head,
    )


def _scenario(data: JsonValue, index: int, head: Path) -> TourScenario:
    label = f"scenarios[{index}]"
    mapping = _object(data, label)
    identifier = _text(mapping, "id", label)
    if _SCENARIO_ID.fullmatch(identifier) is None:
        raise ValueError(f"{label}.id is invalid: {identifier!r}")
    sentence = _text(mapping, "sentence", label)
    new = mapping.get("new")
    if type(new) is not bool:
        raise ValueError(f"{label}.new must be a boolean")
    result_value = mapping.get("result")
    if result_value not in ("passed", "failed"):
        raise ValueError(f"{label}.result must be passed or failed")
    result: TourResult = "passed" if result_value == "passed" else "failed"
    error = _optional_text(mapping, "error", label)
    screenshot = _optional_text(mapping, "screenshot", label)
    before_error = _optional_text(mapping, "before_error", label)
    if result == "failed":
        if error is None:
            raise ValueError(f"{label} failed without an error")
        if screenshot is None:
            raise ValueError(f"{label} failed without a failure screenshot")
        _path_in(head, screenshot, f"{label}.screenshot")
    clip = _text(mapping, "clip", label)
    _path_in(head, clip, f"{label}.clip")
    if not clip.endswith(".webm"):
        raise ValueError(f"{label}.clip must be a WebM file: {clip!r}")
    images = _list(mapping.get("images"), f"{label}.images")
    parsed_images: list[TourImage] = []
    pairs: set[tuple[str, int]] = set()
    for image_index, raw_image in enumerate(images):
        image_label = f"{label}.images[{image_index}]"
        image = _object(raw_image, image_label)
        name = _text(image, "name", image_label)
        if "\x00" in name or "\\" in name or "/" in name:
            raise ValueError(f"{image_label}.name is invalid: {name!r}")
        width = image.get("width")
        if type(width) is not int or width not in _WIDTHS:
            raise ValueError(f"{image_label}.width must be 390 or 1280")
        if (name, width) in pairs:
            raise ValueError(f"{label} has duplicate image {name!r} at {width}")
        pairs.add((name, width))
        after = _text(image, "after", image_label)
        before = _optional_text(image, "before", image_label)
        _image_file(head, after, width, f"{image_label}.after")
        if before is not None:
            _image_file(head, before, width, f"{image_label}.before")
        parsed_images.append(TourImage(name, width, before, after))
    parsed_images.sort(key=lambda image: (image.name, image.width))
    return TourScenario(
        id=identifier,
        sentence=sentence,
        new=new,
        result=result,
        error=error,
        screenshot=screenshot,
        clip=clip,
        images=tuple(parsed_images),
        before_error=before_error,
    )

"""Read and validate a retained inline demo manifest for one revision."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

DemoKind = Literal["http", "text", "diff", "html"]
_REVISION = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
_KINDS = frozenset({"http", "text", "diff", "html"})
_MAX_SCENARIOS = 20
_MAX_PAYLOAD = 65536
_SCENARIO_FIELDS = (
    "id",
    "title",
    "short",
    "trigger",
    "summary_before",
    "summary_after",
    "changed",
    "kind",
    "before",
    "after",
    "files",
)


@dataclass(frozen=True)
class DemoScenario:
    id: str
    title: str
    short: str
    trigger: str
    summary_before: str
    summary_after: str
    changed: bool
    kind: DemoKind
    before: str
    after: str
    files: tuple[str, ...]


@dataclass(frozen=True)
class DemoManifest:
    revision: str
    base: str
    digest: str
    probe: str
    scenarios: tuple[DemoScenario, ...]


def read_demo_media(deliver_dir: Path, revision: str) -> DemoManifest | None:
    """Return the typed demo manifest, None when absent, or raise ValueError."""
    if not _REVISION.fullmatch(revision):
        raise ValueError(f"invalid demo revision {revision!r}")
    demo = deliver_dir / "demo"
    head = demo / revision
    manifest = head / "manifest.json"
    _refuse_symlink(demo, "demo/")
    _refuse_symlink(head, f"{revision}/")
    _refuse_symlink(manifest, "manifest.json")
    if not manifest.is_file():
        return None
    try:
        raw = manifest.read_text(encoding="utf-8")
        data: object = json.loads(raw)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"malformed demo manifest: {error}") from error
    return _manifest(data, revision)


def _refuse_symlink(path: Path, label: str) -> None:
    try:
        linked = path.is_symlink()
    except OSError as error:
        raise ValueError(f"cannot read demo path {label}: {error}") from error
    if linked:
        raise ValueError(f"demo path {label} must not be a symlink")


def _manifest(data: object, revision: str) -> DemoManifest:
    mapping = _object(data, "manifest")
    stored = _text(mapping, "revision")
    if stored != revision:
        raise ValueError("demo manifest revision does not match the requested revision")
    scenarios = mapping.get("scenarios")
    if not isinstance(scenarios, list):
        raise ValueError("demo manifest scenarios must be a list")
    if len(scenarios) > _MAX_SCENARIOS:
        raise ValueError("demo manifest has more than 20 scenarios")
    return DemoManifest(
        revision=stored,
        base=_text(mapping, "base"),
        digest=_text(mapping, "digest"),
        probe=_text(mapping, "probe"),
        scenarios=tuple(_scenario(item, index) for index, item in enumerate(scenarios)),
    )


def _scenario(data: object, index: int) -> DemoScenario:
    mapping = _object(data, f"scenarios[{index}]")
    missing = [field for field in _SCENARIO_FIELDS if field not in mapping]
    if missing:
        raise ValueError(f"scenarios[{index}] is missing {missing[0]}")
    kind = mapping["kind"]
    if kind not in _KINDS:
        raise ValueError(f"unknown demo scenario kind {kind!r}")
    changed = mapping["changed"]
    if type(changed) is not bool:
        raise ValueError(f"scenarios[{index}].changed must be a boolean")
    demo_kind: DemoKind
    if kind == "http" or kind == "text" or kind == "diff" or kind == "html":
        demo_kind = kind
    else:
        raise ValueError(f"unknown demo scenario kind {kind!r}")
    return DemoScenario(
        id=_text(mapping, "id"),
        title=_text(mapping, "title"),
        short=_text(mapping, "short"),
        trigger=_text(mapping, "trigger"),
        summary_before=_text(mapping, "summary_before"),
        summary_after=_text(mapping, "summary_after"),
        changed=changed,
        kind=demo_kind,
        before=_payload(mapping, "before", index),
        after=_payload(mapping, "after", index),
        files=_files(mapping.get("files"), index),
    )


def _payload(mapping: dict[str, object], field: str, index: int) -> str:
    value = mapping[field]
    if not isinstance(value, str):
        raise ValueError(f"scenarios[{index}].{field} must be a string")
    try:
        size = len(value.encode("utf-8"))
    except UnicodeError as error:
        raise ValueError(f"scenarios[{index}].{field} is not valid UTF-8") from error
    if size > _MAX_PAYLOAD:
        raise ValueError(f"scenarios[{index}].{field} exceeds 65536 UTF-8 bytes")
    return value


def _files(value: object, index: int) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError(f"scenarios[{index}].files must be a list")
    files: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item:
            raise ValueError(f"scenarios[{index}].files entries must be non-empty strings")
        if "\\" in item or item.startswith("/") or ".." in PurePosixPath(item).parts:
            raise ValueError(
                f"scenarios[{index}].files entry {item!r} is not a repo-relative POSIX path"
            )
        if PurePosixPath(item).is_absolute() or item != PurePosixPath(item).as_posix():
            raise ValueError(
                f"scenarios[{index}].files entry {item!r} is not a repo-relative POSIX path"
            )
        files.append(item)
    return tuple(files)


def _object(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    typed: dict[str, object] = {}
    for key, item in value.items():
        if not isinstance(key, str):
            raise ValueError(f"{label} keys must be strings")
        typed[key] = item
    return typed


def _text(mapping: dict[str, object], field: str) -> str:
    value = mapping.get(field)
    if not isinstance(value, str):
        raise ValueError(f"demo manifest {field} must be a string")
    if field == "revision" and not value:
        raise ValueError("demo manifest revision must be a non-empty string")
    return value

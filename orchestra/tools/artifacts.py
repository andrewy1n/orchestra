from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


class ArtifactError(Exception):
    pass


@dataclass(frozen=True)
class PinnedArtifact:
    path: str
    sha256: str
    size: int
    text: str | None


_LANGUAGE_BY_SUFFIX: dict[str, str] = {
    ".html": "html",
    ".css": "css",
    ".svg": "xml",
    ".md": "markdown",
    ".json": "json",
    ".mmd": "mermaid",
    ".py": "python",
    ".ts": "ts",
    ".svelte": "svelte",
}


def _relative_path(raw_path: str) -> str:
    if not raw_path or raw_path.startswith("/") or "\\" in raw_path:
        raise ArtifactError(f"invalid pinned artifact path: {raw_path}")
    path = PurePosixPath(raw_path)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ArtifactError(f"invalid pinned artifact path: {raw_path}")
    return path.as_posix()


def _resolve_pinned(root: Path, raw_path: str) -> tuple[str, Path]:
    relative = _relative_path(raw_path)
    root_resolved = root.resolve()
    resolved = (root_resolved / relative).resolve()
    if not resolved.is_relative_to(root_resolved):
        raise ArtifactError(f"pinned artifact escapes root: {raw_path}")
    if not resolved.is_file():
        raise ArtifactError(f"missing pinned artifact: {raw_path}")
    return relative, resolved


def _continuation(byte: int) -> bool:
    return 0x80 <= byte <= 0xBF


# RFC 3629: reject overlong forms and UTF-16 surrogates (U+D800..U+DFFF).
def _is_valid_utf8(data: bytes) -> bool:
    index = 0
    size = len(data)
    while index < size:
        lead = data[index]
        if lead <= 0x7F:
            index += 1
            continue
        if 0xC2 <= lead <= 0xDF:
            span = 2
            minimum = 0x80
            maximum = 0xBF
        elif lead == 0xE0:
            span = 3
            minimum = 0xA0
            maximum = 0xBF
        elif 0xE1 <= lead <= 0xEC or 0xEE <= lead <= 0xEF:
            span = 3
            minimum = 0x80
            maximum = 0xBF
        elif lead == 0xED:
            span = 3
            minimum = 0x80
            maximum = 0x9F
        elif lead == 0xF0:
            span = 4
            minimum = 0x90
            maximum = 0xBF
        elif 0xF1 <= lead <= 0xF3:
            span = 4
            minimum = 0x80
            maximum = 0xBF
        elif lead == 0xF4:
            span = 4
            minimum = 0x80
            maximum = 0x8F
        else:
            return False
        if index + span > size or not minimum <= data[index + 1] <= maximum:
            return False
        if any(not _continuation(data[index + offset]) for offset in range(2, span)):
            return False
        index += span
    return True


def read_artifact_bytes(root: Path, artifact_paths: Sequence[str]) -> dict[str, bytes]:
    contents: dict[str, bytes] = {}
    for raw_path in artifact_paths:
        relative, resolved = _resolve_pinned(root, raw_path)
        contents[relative] = resolved.read_bytes()
    return contents


def load_pinned_artifacts(root: Path, artifact_paths: Sequence[str]) -> tuple[PinnedArtifact, ...]:
    loaded: list[PinnedArtifact] = []
    for raw_path in artifact_paths:
        relative, resolved = _resolve_pinned(root, raw_path)
        data = resolved.read_bytes()
        text: str | None = data.decode("utf-8") if _is_valid_utf8(data) else None
        loaded.append(
            PinnedArtifact(
                path=relative,
                sha256=hashlib.sha256(data).hexdigest(),
                size=len(data),
                text=text,
            )
        )
    return tuple(loaded)


def _language(path: str) -> str:
    return _LANGUAGE_BY_SUFFIX.get(PurePosixPath(path).suffix.lower(), "")


def _opening_fence(text: str) -> str:
    longest = 0
    run = 0
    for char in text:
        if char == "`":
            run += 1
            longest = max(longest, run)
        else:
            run = 0
    return "`" * max(3, longest + 1)


def render_pinned_artifacts(artifacts: Sequence[PinnedArtifact]) -> str:
    if not artifacts:
        return ""
    blocks: list[str] = []
    for artifact in artifacts:
        heading = f"### `{artifact.path}`"
        if artifact.text is None:
            blocks.append(
                f"{heading}\n\n_Binary artifact ({artifact.size} bytes, sha256:{artifact.sha256})_"
            )
            continue
        fence = _opening_fence(artifact.text)
        code = artifact.text if artifact.text.endswith("\n") else f"{artifact.text}\n"
        blocks.append(f"{heading}\n\n{fence}{_language(artifact.path)}\n{code}{fence}")
    return "\n\n".join(blocks)

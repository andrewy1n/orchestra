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


# U+FFFD from errors="replace" re-encodes to valid UTF-8, so only real UTF-8 round-trips.
def _decode_strict_utf8(data: bytes) -> str | None:
    decoded = data.decode("utf-8", errors="replace")
    return decoded if decoded.encode("utf-8") == data else None


def read_artifact_bytes(root: Path, artifact_paths: Sequence[str]) -> dict[str, bytes]:
    contents: dict[str, bytes] = {}
    for raw_path in artifact_paths:
        relative, resolved = _resolve_pinned(root, raw_path)
        contents[relative] = resolved.read_bytes()
    return contents


def load_pinned_artifacts_with_bytes(
    root: Path, artifact_paths: Sequence[str]
) -> tuple[tuple[PinnedArtifact, ...], dict[str, bytes]]:
    loaded: list[PinnedArtifact] = []
    contents: dict[str, bytes] = {}
    for raw_path in artifact_paths:
        relative, resolved = _resolve_pinned(root, raw_path)
        data = resolved.read_bytes()
        contents[relative] = data
        loaded.append(
            PinnedArtifact(
                path=relative,
                sha256=hashlib.sha256(data).hexdigest(),
                size=len(data),
                text=_decode_strict_utf8(data),
            )
        )
    return tuple(loaded), contents


def load_pinned_artifacts(root: Path, artifact_paths: Sequence[str]) -> tuple[PinnedArtifact, ...]:
    loaded, _artifact_bytes = load_pinned_artifacts_with_bytes(root, artifact_paths)
    return loaded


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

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
    revision_id: str | None = None

    @classmethod
    def from_bytes(
        cls, path: str, data: bytes, *, binary: bool = False, revision_id: str | None = None
    ) -> PinnedArtifact:
        return cls(
            path=path,
            sha256=hashlib.sha256(data).hexdigest(),
            size=len(data),
            text=None if binary else _decode_strict_utf8(data),
            revision_id=revision_id,
        )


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


def relative_path(raw_path: str) -> str:
    if not raw_path or raw_path.startswith("/") or "\\" in raw_path:
        raise ArtifactError(f"invalid pinned artifact path: {raw_path}")
    path = PurePosixPath(raw_path)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ArtifactError(f"invalid pinned artifact path: {raw_path}")
    return path.as_posix()


def resolve_pinned(root: Path, raw_path: str) -> tuple[str, Path]:
    relative = relative_path(raw_path)
    root_resolved = root.resolve()
    resolved = (root_resolved / relative).resolve()
    if not resolved.is_relative_to(root_resolved):
        raise ArtifactError(f"pinned artifact escapes root: {raw_path}")
    if not resolved.is_file():
        raise ArtifactError(f"missing pinned artifact: {raw_path}")
    return relative, resolved


def local_bytes(root: Path, relative: str) -> bytes | None:
    candidate = root / relative
    return candidate.read_bytes() if candidate.is_file() else None


def latest_file(directory: Path) -> str | None:
    if not directory.is_dir():
        return None
    files = sorted(path for path in directory.iterdir() if path.is_file())
    return str(files[-1]) if files else None


# U+FFFD from errors="replace" re-encodes to valid UTF-8, so only real UTF-8 round-trips.
def _decode_strict_utf8(data: bytes) -> str | None:
    decoded = data.decode("utf-8", errors="replace")
    return decoded if decoded.encode("utf-8") == data else None


def read_artifact_bytes(root: Path, artifact_paths: Sequence[str]) -> dict[str, bytes]:
    contents: dict[str, bytes] = {}
    for raw_path in artifact_paths:
        relative, resolved = resolve_pinned(root, raw_path)
        if relative in contents:
            raise ArtifactError(f"duplicate pinned artifact path: {relative}")
        contents[relative] = resolved.read_bytes()
    return contents


def load_pinned_artifacts_with_bytes(
    root: Path, artifact_paths: Sequence[str]
) -> tuple[tuple[PinnedArtifact, ...], dict[str, bytes]]:
    contents = read_artifact_bytes(root, artifact_paths)
    return tuple(PinnedArtifact.from_bytes(path, data) for path, data in contents.items()), contents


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
            detail = f"_Binary artifact ({artifact.size} bytes, sha256:{artifact.sha256})"
            if artifact.revision_id is not None:
                detail += f". Retrieve exact bytes with `orchestra artifact export --id {artifact.revision_id}`"
            blocks.append(f"{heading}\n\n{detail}_")
            continue
        fence = _opening_fence(artifact.text)
        code = artifact.text if artifact.text.endswith("\n") else f"{artifact.text}\n"
        blocks.append(f"{heading}\n\n{fence}{_language(artifact.path)}\n{code}{fence}")
    return "\n\n".join(blocks)

"""Keep artifact markup behind isolated renderers."""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "dashboard/frontend/src"
SCREENS = SRC / "lib/screens"
MARKUP_SINK = re.compile(
    r"\{@html\b|\b(?:innerHTML|outerHTML|insertAdjacentHTML|srcdoc|createContextualFragment)\b"
    r"|\bdocument\s*\.\s*write(?:ln)?\s*\("
    r"|\b(?:DOMParser|parseFromString|setHTMLUnsafe|setHTML|parseHTMLUnsafe|parseHTML"
    r"|importNode|adoptNode|createRange|createElementNS|cloneNode)\b"
    r"|\bnew\s+Range\b"
    r"|\bcreateElement\s*\(\s*(?!['\"]iframe['\"]\s*\))"
)
IMPORTS = re.compile(r"\b(?:from\s+|import\s*(?:\(\s*)?)['\"]([^'\"]+)['\"]")


def _local_import(path: Path, specifier: str) -> Path | None:
    if specifier.startswith("$lib/"):
        base = SRC / "lib" / specifier.removeprefix("$lib/")
    elif specifier.startswith("."):
        base = path.parent / specifier
    elif specifier.startswith("/src/"):
        base = SRC / specifier.removeprefix("/src/")
    else:
        return None
    stem = base.with_suffix("") if base.suffix == ".js" else base
    candidates = (
        base,
        *(Path(f"{stem}{suffix}") for suffix in (".ts", ".js", ".svelte")),
        *(base / f"index{suffix}" for suffix in (".ts", ".js")),
    )
    return next((candidate.resolve() for candidate in candidates if candidate.is_file()), None)


def test_artifact_preview_does_not_insert_live_markup() -> None:
    artifacts = SCREENS / "artifacts"
    pending = [*artifacts.glob("*.svelte"), *(SCREENS / "phase").glob("Artifact*.svelte")]
    scanned: set[Path] = set()
    while pending:
        path = pending.pop()
        if path in scanned:
            continue
        scanned.add(path)
        source = path.read_text()
        assert not (sinks := MARKUP_SINK.findall(source)), (path, sinks)
        for specifier in IMPORTS.findall(source):
            assert specifier != "mermaid" and not specifier.startswith("mermaid/"), path
            dependency = _local_import(path, specifier)
            if dependency is not None:
                pending.append(dependency)

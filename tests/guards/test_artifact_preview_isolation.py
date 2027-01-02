"""Keep artifact markup behind isolated renderers."""

import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "dashboard/frontend/src"
SCREENS = SRC / "lib/screens"

ALLOWED = (
    'document.createElement("iframe")',
    "document.body.append(frame)",
    "frame.contentWindow?.postMessage(",
    "window.location",
    "window.history",
    "window.setTimeout(",
    "window.clearTimeout(",
    'window.addEventListener("hashchange"',
    'window.removeEventListener("hashchange"',
    "return window.localStorage;",
    'typeof window === "undefined"',
    'root: HTMLElement | null = typeof document === "undefined" ? null : document.documentElement,',
    "root: HTMLElement = document.documentElement,",
    'frame.setAttribute("aria-hidden", "true")',
    '{ attributes: true, attributeFilter: ["data-theme"] }',
    "document.createRange()",
    "document.fonts?.ready",
)
FORBIDDEN = re.compile(
    r"\{@html\b"
    r"|\b(?:document|Document|DocumentFragment|ownerDocument|contentDocument|contentWindow"
    r"|getRootNode|implementation|DOMParser|Range|XMLSerializer|XSLTProcessor"
    r"|window|globalThis|self|eval|Function"
    r"|innerHTML|outerHTML|insertAdjacentHTML|setHTML|setHTMLUnsafe|parseHTML|parseHTMLUnsafe"
    r"|srcdoc|createContextualFragment|importNode|adoptNode"
    r"|setAttribute\w*|toggleAttribute|createAttribute\w*|attributes)\b"
    r"|(?<![\w.$-])(?:top|parent|frames|opener)\s*(?:\[|\.|\?\.)"
)
COMMENTS = re.compile(r"/\*.*?\*/|^\s*//.*$", re.DOTALL | re.MULTILINE)
IMPORTS = re.compile(r"\b(?:from\s+|import\s*(?:\(\s*)?)['\"]([^'\"]+)['\"]")


def _violations(source: str) -> list[str]:
    source = re.sub(r"\s+", " ", COMMENTS.sub("", source))
    for snippet in ALLOWED:
        source = source.replace(snippet, "")
    return FORBIDDEN.findall(source)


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


def _preview_sources() -> set[Path]:
    pending = [
        *(SCREENS / "artifacts").glob("*.svelte"),
        *(SCREENS / "phase").glob("Artifact*.svelte"),
    ]
    scanned: set[Path] = set()
    while pending:
        path = pending.pop().resolve()
        if path in scanned:
            continue
        scanned.add(path)
        for specifier in IMPORTS.findall(path.read_text()):
            assert specifier != "mermaid" and not specifier.startswith("mermaid/"), path
            dependency = _local_import(path, specifier)
            if dependency is not None:
                pending.append(dependency)
    return scanned


def test_artifact_preview_does_not_insert_live_markup() -> None:
    sources = _preview_sources()
    assert {SCREENS / "artifacts/content.ts", SRC / "markdown.ts"} <= sources
    for path in sources:
        assert not (found := _violations(path.read_text())), (path, found)


@pytest.mark.parametrize(
    "source",
    [
        "{@html body}",
        "el.innerHTML = body;",
        "el.setHTMLUnsafe(body);",
        "new DOMParser().parseFromString(body, 'text/html');",
        "const doc = document.implementation.createHTMLDocument(); doc.body.append(x);",
        "el.ownerDocument.createRange().createContextualFragment(body);",
        "el.getRootNode().body.append(node);",
        "const d = new Document();",
        "new Range().createContextualFragment(body);",
        "globalThis['docu' + 'ment'];",
        "window['document'];",
        "frame.contentWindow.document.write(body);",
        "new Function('return this')();",
        "eval(body);",
        "top['docu' + 'ment'];",
        "opener.document;",
        'document.createElement("div");',
        'fetch("http://x"); document.write(body); // note',
        "document.documentElement.ownerDocument;",
        'document.documentElement.setAttribute("onclick", body);',
        'el.setAttribute("onerror", body);',
        'el.setAttributeNS(null, "onload", body);',
        "el.attributes.setNamedItem(attr);",
        "const root = document.documentElement;",
        "document.createRange().createContextualFragment(body);",
        "document.fonts.ownerDocument;",
    ],
)
def test_guard_rejects_markup_paths(source: str) -> None:
    assert _violations(source)


@pytest.mark.parametrize("source", ALLOWED)
def test_guard_allows_the_listed_calls(source: str) -> None:
    assert not _violations(source)

"""Keep artifact markup behind isolated renderers."""

import re
from pathlib import Path

SCREENS = Path(__file__).resolve().parents[2] / "dashboard/frontend/src/lib/screens"
MARKUP_SINK = re.compile(r"\{@html\s+[^}]+\}|\b(?:innerHTML|outerHTML|insertAdjacentHTML|srcdoc)\b")
ESCAPED_MARKDOWN = r'{@html renderMarkdown(content.source.replace(/\r\n?/g, "\n"), linkCtx)}'


def test_artifact_preview_does_not_insert_live_markup() -> None:
    artifacts = SCREENS / "artifacts"
    preview = artifacts / "ArtifactPreview.svelte"
    sources = [
        path
        for path in artifacts.rglob("*")
        if path.suffix in {".svelte", ".ts", ".js"} and not path.name.endswith(".test.ts")
    ]
    sources.extend((SCREENS / "phase").glob("Artifact*.svelte"))
    sources.append(SCREENS / "phase/artifactModel.ts")
    for path in sources:
        source = path.read_text()
        sinks = MARKUP_SINK.findall(source)
        if path == preview:
            assert 'import { renderMarkdown } from "../../../markdown";' in source
            assert sinks == [ESCAPED_MARKDOWN], (path, sinks)
        else:
            assert not sinks, (path, sinks)

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WALKTHROUGH = ROOT / "dashboard" / "frontend" / "e2e" / "walkthrough.ts"
CAPTURE_CONFIG = ROOT / "dashboard" / "frontend" / "playwright.capture.config.ts"
HELPER = "assertWalkthroughWithinLimit"


def test_walkthrough_calls_the_limit_helper() -> None:
    text = WALKTHROUGH.read_text(encoding="utf-8")
    assert re.search(
        rf"import\s*\{{[^}}]*\b{HELPER}\b[^}}]*\}}\s*from\s*[\"'][^\"']*walkthroughLimit",
        text,
    )
    assert re.search(rf"\b{HELPER}\s*\(", text)
    assert "toBeLessThan" not in text
    assert "64_000" not in text


def test_capture_config_uses_the_timeout_constant() -> None:
    text = CAPTURE_CONFIG.read_text(encoding="utf-8")
    assert re.search(
        r"import\s*\{[^}]*\bCAPTURE_TEST_TIMEOUT_MS\b[^}]*\}\s*from\s*[\"'][^\"']*walkthroughLimit",
        text,
    )
    assert re.search(r"^\ttimeout:\s*CAPTURE_TEST_TIMEOUT_MS\s*,", text, re.MULTILINE)
    assert re.search(r"^\ttimeout:\s*\d", text, re.MULTILINE) is None

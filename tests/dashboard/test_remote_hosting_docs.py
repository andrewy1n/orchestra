import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GUIDE_PATH = "docs/guides/private-dashboard-hosting.md"


@pytest.fixture
def guide() -> str:
    return (ROOT / GUIDE_PATH).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "required",
    [
        "same absolute path",
        "git switch --detach",
        "orchestra[turso]",
        ".canon/config.json",
        "remote.json",
        "CANON_TURSO_AUTH_TOKEN",
        "uv run canon sync",
        "dashboard/bin/deploy install --git-fetch",
        "tailscale serve --bg 8765",
        "127.0.0.1",
        "Send Only",
        "Receive Only",
        "<git-common-dir>/orchestra/deliver/",
    ],
)
def test_guide_covers_required_content(guide: str, required: str) -> None:
    assert required in guide


@pytest.mark.parametrize("forbidden", ["funnel", "0.0.0.0"])
def test_guide_never_exposes_a_public_address(guide: str, forbidden: str) -> None:
    assert forbidden not in guide.lower()


def test_guide_orders_the_setup_steps(guide: str) -> None:
    steps = [
        "same absolute path",
        "git switch --detach",
        "orchestra[turso]",
        ".canon/config.json",
        "remote.json",
        "uv run canon sync",
        "dashboard/bin/deploy install --git-fetch",
        "tailscale serve --bg 8765",
        "Send Only",
    ]
    positions = [guide.index(step) for step in steps]
    assert positions == sorted(positions)


def test_readme_web_dashboard_section_links_guide() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    section = re.search(r"^## Web dashboard\n(.*?)(?=^## )", readme, re.MULTILINE | re.DOTALL)
    assert section is not None
    assert f"({GUIDE_PATH})" in section.group(1)

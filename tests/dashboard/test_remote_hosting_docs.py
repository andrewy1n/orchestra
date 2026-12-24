import re
from pathlib import Path

import pytest

from orchestra.canon.remote import REMOTE_CONFIG_NAME, load_remote_config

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
        "auth_token_file",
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


def test_guide_remote_config_needs_no_token_in_the_environment(
    guide: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    block = re.search(r"```json\n(.*?)```", guide, re.DOTALL)
    assert block is not None
    text = block.group(1).replace("<database>-<org>", "db-org")
    (tmp_path / REMOTE_CONFIG_NAME).write_text(text, encoding="utf-8")
    token = tmp_path / ".config" / "orchestra" / "turso-token"
    token.parent.mkdir(parents=True)
    token.write_text("secret\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CANON_TURSO_AUTH_TOKEN", raising=False)

    config = load_remote_config(tmp_path)

    assert config is not None
    assert config.auth_token == "secret"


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

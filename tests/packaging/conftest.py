from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session", autouse=True)
def frontend_bundle_is_built() -> None:
    index = ROOT / "dashboard" / "frontend" / "dist" / "index.html"
    if not index.is_file():
        pytest.fail(f"{index} is missing; run `npm run build` in dashboard/frontend first")

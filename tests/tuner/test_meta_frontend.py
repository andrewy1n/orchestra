from __future__ import annotations

import pytest

from orchestra.tuner.meta.diff import ChangedFile
from orchestra.tuner.meta.frontend import (
    has_frontend_change,
    is_frontend_path,
    is_frontend_test,
)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("dashboard/frontend/src/theme.test.ts", True),
        ("dashboard/frontend/src/lib/screens/phase/StabilizeView.test.ts", True),
        ("dashboard/frontend/src/Widget.test.tsx", True),
        ("dashboard/frontend/e2e/app.spec.ts", True),
        ("dashboard/frontend/e2e/nested/flow.spec.ts", True),
        ("dashboard/frontend/src/theme.ts", False),
        ("dashboard/frontend/src/theme.test.js", False),
        ("dashboard/frontend/e2e/serve.py", False),
        ("dashboard/frontend/package.json", False),
        ("tests/test_theme.py", False),
        ("other/src/theme.test.ts", False),
        ("dashboard/backend/app.py", False),
    ],
)
def test_is_frontend_test_matches_vitest_and_playwright_paths(path: str, expected: bool) -> None:
    assert is_frontend_test(path) is expected


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("dashboard/frontend", True),
        ("dashboard/frontend/src/theme.ts", True),
        ("dashboard/frontend/e2e/app.spec.ts", True),
        ("dashboard/backend/app.py", False),
        ("dashboard/frontend-extra/src/theme.ts", False),
        ("tests/test_theme.py", False),
    ],
)
def test_is_frontend_path_is_limited_to_the_dashboard_frontend(path: str, expected: bool) -> None:
    assert is_frontend_path(path) is expected


def test_has_frontend_change_detects_any_frontend_path() -> None:
    assert has_frontend_change((ChangedFile("dashboard/frontend/src/theme.ts", "M"),))
    assert not has_frontend_change(
        (ChangedFile("app.py", "M"), ChangedFile("tests/test_a.py", "A"))
    )

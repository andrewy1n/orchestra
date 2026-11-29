import ast
from pathlib import Path

import pytest

from tests import layout_support
from tests.guard_scan import DEFAULT_ROOTS

TESTS = Path(__file__).resolve().parent
GUARD_MODULES = (
    "layout_support.py",
    "test_component_layout.py",
    "foreign_payload_support.py",
    "test_git_client_only.py",
    "package_order_support.py",
    "model_io_support.py",
)


def _imports_guard_scan(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return any(
        isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "tests.guard_scan"
        for node in ast.walk(tree)
    )


@pytest.mark.parametrize("name", GUARD_MODULES)
def test_named_guard_scans_through_the_shared_helper(name: str):
    path = TESTS / name
    assert path.is_file(), f"named guard module is missing: {name}"
    assert _imports_guard_scan(path), f"{name} does not import tests.guard_scan"


def test_layout_guard_scan_roots_include_every_default_root():
    assert set(DEFAULT_ROOTS) <= set(layout_support.SCAN_DIRS)

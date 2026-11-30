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


def calls_scan_python(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    aliases = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and node.level == 0
        and node.module == "tests.guard_scan"
        for alias in node.names
        if alias.name == "scan_python"
    }
    return any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in aliases
        for node in ast.walk(tree)
    )


@pytest.mark.parametrize("name", GUARD_MODULES)
def test_named_guard_scans_through_the_shared_helper(name: str):
    path = TESTS / name
    assert path.is_file(), f"named guard module is missing: {name}"
    assert calls_scan_python(path), f"{name} never calls scan_python"


def test_layout_guard_scan_roots_include_every_default_root():
    assert set(DEFAULT_ROOTS) <= set(layout_support.SCAN_DIRS)


@pytest.mark.parametrize("name", GUARD_MODULES)
def test_named_guard_calls_scan_python(name: str):
    from tests.test_guard_scan_adoption import calls_scan_python

    path = TESTS / name
    assert path.is_file(), f"named guard module is missing: {name}"
    assert calls_scan_python(path), f"{name} never calls scan_python"


def test_module_importing_and_calling_scan_python_calls_scan_python(tmp_path: Path):
    from tests.test_guard_scan_adoption import calls_scan_python

    module = tmp_path / "guard.py"
    module.write_text(
        "from tests.guard_scan import scan_python\n\n\ndef run(root):\n    return list(scan_python(root))\n"
    )
    assert calls_scan_python(module) is True


def test_module_importing_scan_python_without_calling_it_does_not_call_scan_python(
    tmp_path: Path,
):
    from tests.test_guard_scan_adoption import calls_scan_python

    module = tmp_path / "guard.py"
    module.write_text("from tests.guard_scan import scan_python\n\nNAME = 'scan_python'\n")
    assert calls_scan_python(module) is False


def test_module_importing_only_the_error_does_not_call_scan_python(tmp_path: Path):
    from tests.test_guard_scan_adoption import calls_scan_python

    module = tmp_path / "guard.py"
    module.write_text("from tests.guard_scan import GuardScanError\n")
    assert calls_scan_python(module) is False

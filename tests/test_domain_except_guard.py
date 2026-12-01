from collections.abc import Sequence
from pathlib import Path

import pytest

from tests.domain_except_support import (
    BOUNDARY_FILE,
    handler_findings,
    load_boundaries,
    matching_modules,
)
from tests.guard_scan import GuardScanError

REPO_ROOT = Path(__file__).resolve().parents[1]


def findings_for(root: Path, source: str) -> list[str]:
    package = root / "pkg"
    package.mkdir()
    (package / "mod.py").write_text(source, encoding="utf-8")
    return handler_findings(root, ["pkg"])


def test_handler_ending_in_return_fails(tmp_path: Path) -> None:
    source = "def load():\n    try:\n        run()\n    except ValueError:\n        return 1\n"
    found = findings_for(tmp_path, source)
    assert len(found) == 1
    assert "pkg/mod.py:4" in found[0]
    assert "ValueError" in found[0]


def test_handler_ending_in_continue_fails(tmp_path: Path) -> None:
    source = (
        "def load(items):\n"
        "    for item in items:\n"
        "        try:\n"
        "            run(item)\n"
        "        except KeyError:\n"
        "            continue\n"
    )
    found = findings_for(tmp_path, source)
    assert len(found) == 1
    assert "pkg/mod.py:5" in found[0]
    assert "KeyError" in found[0]


def test_handler_ending_in_pass_fails(tmp_path: Path) -> None:
    source = "try:\n    run()\nexcept OSError:\n    pass\n"
    found = findings_for(tmp_path, source)
    assert len(found) == 1
    assert "pkg/mod.py:3" in found[0]
    assert "OSError" in found[0]


@pytest.mark.parametrize("body", ["value = None", "log(exc)"])
def test_handler_falling_through_fails(tmp_path: Path, body: str) -> None:
    source = (
        "def load():\n"
        "    try:\n"
        "        run()\n"
        "    except TypeError as exc:\n"
        f"        {body}\n"
        "    return 2\n"
    )
    found = findings_for(tmp_path, source)
    assert len(found) == 1
    assert "pkg/mod.py:4" in found[0]
    assert "TypeError" in found[0]


@pytest.mark.parametrize(
    "last",
    [
        "if flag:\n            raise\n",
        "try:\n            raise\n        finally:\n            cleanup()\n",
        "with lock:\n            raise\n",
        "match mode:\n            case 1:\n                raise\n",
    ],
)
def test_handler_raising_on_some_paths_fails(tmp_path: Path, last: str) -> None:
    source = (
        "def load(flag, lock, mode):\n"
        "    try:\n"
        "        run()\n"
        "    except RuntimeError:\n"
        f"        {last}"
    )
    found = findings_for(tmp_path, source)
    assert len(found) == 1
    assert "pkg/mod.py:4" in found[0]
    assert "RuntimeError" in found[0]


@pytest.mark.parametrize("last", ["raise", "raise DomainError(str(exc)) from exc"])
def test_handler_ending_in_raise_passes(tmp_path: Path, last: str) -> None:
    source = (
        "def load():\n"
        "    try:\n"
        "        run()\n"
        "    except ValueError as exc:\n"
        "        log(exc)\n"
        f"        {last}\n"
    )
    assert findings_for(tmp_path, source) == []


HANDLER = "try:\n    run()\nexcept OSError:\n    pass\n"


def seed_modules(root: Path, names: Sequence[str]) -> None:
    for name in names:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(HANDLER, encoding="utf-8")


def test_boundary_module_handler_skipped(tmp_path: Path) -> None:
    seed_modules(tmp_path, ["pkg/cli.py", "pkg/core.py", "pkg/server/app.py"])
    both = handler_findings(tmp_path, ["pkg"], boundaries=["pkg/cli.py"])
    assert len(both) == 2
    assert not any("pkg/cli.py" in line for line in both)
    nested = handler_findings(tmp_path, ["pkg"], boundaries=["pkg/server/**"])
    assert len(nested) == 2
    assert not any("pkg/server/app.py" in line for line in nested)
    assert len(handler_findings(tmp_path, ["pkg"])) == 3


def test_boundary_list_is_declared() -> None:
    assert BOUNDARY_FILE.exists()
    globs = load_boundaries(BOUNDARY_FILE)
    assert globs
    matches = matching_modules(REPO_ROOT, globs)
    assert [glob for glob, modules in matches.items() if not modules] == []


def test_missing_boundary_file_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(GuardScanError):
        load_boundaries(tmp_path / "absent.txt")

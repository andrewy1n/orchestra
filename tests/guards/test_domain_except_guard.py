import re
from collections.abc import Sequence
from pathlib import Path

import pytest

from tests.domain_except_support import (
    BOUNDARY_FILE,
    EXCEPTION_FILE,
    contract_findings,
    handler_findings,
    load_boundaries,
    load_exceptions,
    load_suppresses,
    matching_modules,
)
from tests.guard_scan import GuardScanError

REPO_ROOT = Path(__file__).resolve().parents[2]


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
        "if flag:\n            return None\n        raise\n",
        "if flag:\n            continue\n        raise\n",
        "if flag:\n            break\n        raise\n",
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


LOADER = "def load():\n    try:\n        run()\n    except OSError:\n        return 1\n"
RAISER = "def load():\n    try:\n        run()\n    except OSError:\n        raise\n"


def write_entries(root: Path, *tables: str) -> Path:
    target = root / "domain_except.toml"
    target.write_text("".join(tables), encoding="utf-8")
    return target


def entry_table(function: str = "load", reason: str | None = "boundary retry") -> str:
    reason_line = "" if reason is None else f'reason = "{reason}"\n'
    return (
        "[[handler]]\n"
        'path = "pkg/mod.py"\n'
        f'function = "{function}"\n'
        'catches = ["OSError"]\n'
        "index = 0\n"
        f"{reason_line}"
    )


def findings_with_entry(root: Path, source: str, table: str) -> list[str]:
    package = root / "pkg"
    package.mkdir()
    (package / "mod.py").write_text(source, encoding="utf-8")
    entries = load_exceptions(write_entries(root, table))
    return handler_findings(root, ["pkg"], exceptions=entries)


def test_listed_handler_passes(tmp_path: Path) -> None:
    assert findings_with_entry(tmp_path, LOADER, entry_table()) == []
    unlisted = tmp_path / "unlisted"
    unlisted.mkdir()
    assert len(findings_for(unlisted, LOADER)) == 1


@pytest.mark.parametrize("reason", ["", None])
def test_entry_without_reason_fails(tmp_path: Path, reason: str | None) -> None:
    found = findings_with_entry(tmp_path, LOADER, entry_table(reason=reason))
    assert len(found) == 1
    assert "pkg/mod.py" in found[0]
    assert "load" in found[0]
    assert "reason" in found[0]


def test_entry_for_missing_handler_fails(tmp_path: Path) -> None:
    found = findings_with_entry(tmp_path, LOADER, entry_table(function="gone"))
    assert any("gone" in line and "stale" in line for line in found)


def test_entry_for_raising_handler_fails(tmp_path: Path) -> None:
    found = findings_with_entry(tmp_path, RAISER, entry_table())
    assert len(found) == 1
    assert "no longer needed" in found[0]


def test_duplicate_entries_fail_closed(tmp_path: Path) -> None:
    path = write_entries(tmp_path, entry_table(), entry_table(reason="other reason"))
    with pytest.raises(GuardScanError, match="duplicate"):
        load_exceptions(path)


def test_missing_exception_file_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(GuardScanError):
        load_exceptions(tmp_path / "absent.toml")


def contract_findings_for(root: Path, catches: str, contract: str) -> list[str]:
    clause = "except:" if catches == "<bare>" else f"except {catches}:"
    source = f"def load():\n    try:\n        run()\n    {clause}\n        return 1\n"
    names = '"<bare>"' if catches == "<bare>" else f'"{catches}"'
    table = (
        "[[handler]]\n"
        'path = "pkg/mod.py"\n'
        'function = "load"\n'
        f"catches = [{names}]\n"
        "index = 0\n"
        'reason = "boundary retry"\n'
        f'contract = "{contract}"\n'
    )
    package = root / "pkg"
    package.mkdir()
    (package / "mod.py").write_text(source, encoding="utf-8")
    entries = load_exceptions(write_entries(root, table))
    return handler_findings(root, ["pkg"], exceptions=entries)


def test_entry_without_contract_fails(tmp_path: Path) -> None:
    found = contract_findings_for(tmp_path, "StoreError", "")
    assert len(found) == 1
    assert "load" in found[0]
    assert "StoreError" in found[0]
    other = tmp_path / "other"
    other.mkdir()
    assert contract_findings_for(other, "ValueError", "") == []


@pytest.mark.parametrize("catches", ["StoreError", "Exception", "<bare>"])
def test_entry_with_missing_heading_fails(tmp_path: Path, catches: str) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "x.md").write_text("# Title\n\n## Other\n", encoding="utf-8")
    missing = contract_findings_for(tmp_path, catches, "docs/x.md#Missing")
    assert len(missing) == 1
    assert "Missing" in missing[0]
    present = tmp_path / "present"
    present.mkdir()
    (present / "docs").mkdir()
    (present / "docs" / "x.md").write_text("# Title\n\n### Missing\n", encoding="utf-8")
    assert contract_findings_for(present, catches, "docs/x.md#Missing") == []
    nodoc = tmp_path / "nodoc"
    nodoc.mkdir()
    absent = contract_findings_for(nodoc, catches, "docs/x.md#Missing")
    assert len(absent) == 1
    assert "docs/x.md" in absent[0]


SUPPRESS_IMPORT = "from contextlib import suppress\n"
SUPPRESSOR = SUPPRESS_IMPORT + "def load():\n    with suppress(OSError):\n        run()\n"


def suppress_findings_for(root: Path, source: str) -> list[str]:
    package = root / "pkg"
    package.mkdir()
    (package / "mod.py").write_text(source, encoding="utf-8")
    return handler_findings(root, ["pkg"])


def suppress_table(
    function: str = "load",
    reason: str | None = "boundary retry",
    catches: str = "OSError",
    index: int = 0,
    contract: str | None = None,
) -> str:
    reason_line = "" if reason is None else f'reason = "{reason}"\n'
    contract_line = "" if contract is None else f'contract = "{contract}"\n'
    return (
        "[[suppress]]\n"
        'path = "pkg/mod.py"\n'
        f'function = "{function}"\n'
        f'catches = ["{catches}"]\n'
        f"index = {index}\n"
        f"{reason_line}"
        f"{contract_line}"
    )


def findings_with_suppress(root: Path, source: str, *tables: str) -> list[str]:
    package = root / "pkg"
    package.mkdir()
    (package / "mod.py").write_text(source, encoding="utf-8")
    path = write_entries(root, *tables)
    return handler_findings(
        root,
        ["pkg"],
        exceptions=load_exceptions(path),
        suppresses=load_suppresses(path),
    )


@pytest.mark.parametrize(
    "source",
    [
        SUPPRESSOR,
        "from contextlib import suppress as quiet\ndef load():\n    with quiet(OSError):\n        run()\n",
        "import contextlib\ndef load():\n    with contextlib.suppress(OSError):\n        run()\n",
        "import contextlib as ctx\ndef load():\n    with ctx.suppress(OSError):\n        run()\n",
        SUPPRESS_IMPORT + "def load():\n    held = suppress(OSError)\n    return held\n",
    ],
)
def test_unlisted_suppress_call_fails(tmp_path: Path, source: str) -> None:
    found = suppress_findings_for(tmp_path, source)
    assert len(found) == 1
    assert "pkg/mod.py" in found[0]
    assert "load" in found[0]
    assert "OSError" in found[0]
    assert "raise" in found[0]
    assert "entry" in found[0]
    assert "except" not in found[0].replace("domain_except.toml", "")
    assert "pass" not in found[0]


def test_suppress_from_another_module_is_not_a_finding(tmp_path: Path) -> None:
    source = "from other import suppress\ndef load():\n    with suppress(OSError):\n        run()\n"
    assert suppress_findings_for(tmp_path, source) == []


def test_boundary_module_suppress_skipped(tmp_path: Path) -> None:
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "cli.py").write_text(SUPPRESSOR, encoding="utf-8")
    (package / "core.py").write_text(SUPPRESSOR, encoding="utf-8")
    found = handler_findings(tmp_path, ["pkg"], boundaries=["pkg/cli.py"])
    assert len(found) == 1
    assert "pkg/core.py" in found[0]
    assert "pkg/cli.py" not in found[0]


def test_listed_suppress_passes(tmp_path: Path) -> None:
    assert findings_with_suppress(tmp_path, SUPPRESSOR, suppress_table()) == []
    unlisted = tmp_path / "unlisted"
    unlisted.mkdir()
    assert len(suppress_findings_for(unlisted, SUPPRESSOR)) == 1


@pytest.mark.parametrize("reason", ["", None])
def test_suppress_entry_without_reason_fails(tmp_path: Path, reason: str | None) -> None:
    found = findings_with_suppress(tmp_path, SUPPRESSOR, suppress_table(reason=reason))
    assert len(found) == 1
    assert "pkg/mod.py" in found[0]
    assert "load" in found[0]
    assert "reason" in found[0]


def test_suppress_entry_for_missing_call_fails(tmp_path: Path) -> None:
    found = findings_with_suppress(tmp_path, SUPPRESSOR, suppress_table(function="gone"))
    assert any("gone" in line and "stale" in line for line in found)


def test_duplicate_suppress_entries_fail_closed(tmp_path: Path) -> None:
    path = write_entries(tmp_path, suppress_table(), suppress_table(reason="other reason"))
    with pytest.raises(GuardScanError, match="duplicate"):
        load_suppresses(path)


def test_handler_and_suppress_lists_count_indexes_separately(tmp_path: Path) -> None:
    source = (
        SUPPRESS_IMPORT
        + "def load():\n"
        + "    try:\n"
        + "        run()\n"
        + "    except OSError:\n"
        + "        return 1\n"
        + "    with suppress(OSError):\n"
        + "        run()\n"
    )
    handler = entry_table()
    found = findings_with_suppress(tmp_path, source, handler, suppress_table())
    assert found == []


def test_raising_handler_does_not_match_suppress_entry(tmp_path: Path) -> None:
    source = (
        SUPPRESS_IMPORT
        + "class Backend:\n"
        + "    def _sync_connection(self):\n"
        + "        with suppress(*self._db_errors):\n"
        + "            connection.sync()\n"
        + "            return\n"
        + "        try:\n"
        + "            connection.sync()\n"
        + "        except self._db_errors:\n"
        + "            raise\n"
    )
    table = (
        "[[suppress]]\n"
        'path = "pkg/mod.py"\n'
        'function = "Backend._sync_connection"\n'
        'catches = ["_db_errors"]\n'
        "index = 0\n"
        'reason = "retries the sync"\n'
    )
    assert findings_with_suppress(tmp_path, source, table) == []
    other = tmp_path / "handler_only"
    other.mkdir()
    handler = (
        "[[handler]]\n"
        'path = "pkg/mod.py"\n'
        'function = "Backend._sync_connection"\n'
        'catches = ["_db_errors"]\n'
        "index = 0\n"
        'reason = "retries the sync"\n'
    )
    found = findings_with_suppress(other, source, handler)
    assert any("_db_errors" in line and "raise, or ask the user" in line for line in found)
    assert any("no longer needed" in line for line in found)


def test_suppress_entry_does_not_match_handler(tmp_path: Path) -> None:
    found = findings_with_suppress(tmp_path, LOADER, suppress_table())
    assert any("OSError" in line and "load" in line for line in found)
    assert any("stale" in line for line in found)


def suppress_contract_findings_for(root: Path, catches: str, contract: str) -> list[str]:
    source = SUPPRESS_IMPORT + f"def load():\n    with suppress({catches}):\n        run()\n"
    table = suppress_table(catches=catches, contract=contract)
    return findings_with_suppress(root, source, table)


def test_suppress_entry_without_contract_fails(tmp_path: Path) -> None:
    found = suppress_contract_findings_for(tmp_path, "StoreError", "")
    assert len(found) == 1
    assert "load" in found[0]
    assert "StoreError" in found[0]
    other = tmp_path / "other"
    other.mkdir()
    assert suppress_contract_findings_for(other, "ValueError", "") == []


def test_suppress_entry_with_missing_heading_fails(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "x.md").write_text("# Title\n\n## Other\n", encoding="utf-8")
    missing = suppress_contract_findings_for(tmp_path, "StoreError", "docs/x.md#Missing")
    assert len(missing) == 1
    assert "Missing" in missing[0]
    present = tmp_path / "present"
    present.mkdir()
    (present / "docs").mkdir()
    (present / "docs" / "x.md").write_text("# Title\n\n### Missing\n", encoding="utf-8")
    assert suppress_contract_findings_for(present, "StoreError", "docs/x.md#Missing") == []


def test_committed_list_names_contracts() -> None:
    entries = [*load_exceptions(EXCEPTION_FILE), *load_suppresses(EXCEPTION_FILE)]
    assert entries
    assert contract_findings(REPO_ROOT, entries) == []


def test_real_tree_passes_exception_list() -> None:
    found = handler_findings(
        REPO_ROOT,
        ["orchestra", "dashboard"],
        boundaries=load_boundaries(BOUNDARY_FILE),
        exceptions=load_exceptions(EXCEPTION_FILE),
        suppresses=load_suppresses(EXCEPTION_FILE),
    )
    assert found == []


def test_guard_runs_in_the_ci_test_job() -> None:
    assert Path(__file__).parent == REPO_ROOT / "tests" / "guards"
    workflow = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    runs = re.findall(r"run: (uv run pytest .*)", workflow)
    guards = [run for run in runs if run.split()[-1] == "tests/guards"]
    assert len(guards) == 1
    assert "--ignore" not in guards[0]

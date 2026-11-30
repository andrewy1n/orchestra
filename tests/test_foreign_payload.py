"""A component does not read payload fields of record types it does not own.

The scan follows literal reads only: `payload["key"]` and `payload.get("key")` on a receiver
named `payload` (a name or an attribute). A key is foreign when only another component's schema
types define it. Indirect reads, such as a key held in a variable or a payload passed to a helper,
are not followed.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.foreign_payload_support import (
    COMPONENTS,
    foreign_reads,
    load_allowlist,
    owner_map,
    scan_package,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE = REPO_ROOT / "orchestra"
ALLOWLIST = Path(__file__).with_name("foreign_payload_allowlist.txt")


def _allowlist() -> list[str]:
    return load_allowlist(ALLOWLIST)


def test_foreign_payload_reads_match_frozen_allowlist():
    found = scan_package(PACKAGE, owner_map(PACKAGE))
    allowed = set(_allowlist())
    new = sorted(found - allowed)
    stale = sorted(allowed - found)
    assert not new, f"foreign payload reads not in the allowlist: {new}"
    assert not stale, f"stale allowlist entries, remove them: {stale}"


def test_allowlist_is_sorted_and_unique():
    entries = _allowlist()
    assert entries == sorted(set(entries))


def test_seeded_foreign_read_is_flagged():
    owners = {"verify_command": {"score"}, "scope": {"score"}, "attempts": {"tuner"}}
    source = (
        "def run(payload):\n"
        "    a = payload['verify_command']\n"
        "    b = payload.get('scope')\n"
        "    c = payload['attempts']\n"
        "    d = payload['unknown']\n"
    )
    assert foreign_reads(source, "tuner", "orchestra.tuner.seed", owners) == {
        "orchestra.tuner.seed verify_command",
        "orchestra.tuner.seed scope",
    }


def test_key_shared_by_two_components_is_not_flagged():
    owners = {"effort": {"score", "conductor"}}
    source = "def run(payload):\n    return payload['effort']\n"
    assert foreign_reads(source, "tuner", "orchestra.tuner.seed", owners) == set()


def test_indirect_reads_are_not_followed():
    owners = {"verify_command": {"score"}}
    source = "def run(payload):\n    key = 'verify_command'\n    return payload[key]\n"
    assert foreign_reads(source, "tuner", "orchestra.tuner.seed", owners) == set()


def test_missing_allowlist_raises(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        load_allowlist(tmp_path / "absent.txt")


def _seed_package(tmp_path: Path, rel: str, source: str) -> Path:
    package = tmp_path / "orchestra"
    for component in COMPONENTS:
        (package / component).mkdir(parents=True, exist_ok=True)
    path = package / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)
    return package


def test_bypass_missing_allowlist_raises_a_scan_error(tmp_path: Path):
    from tests.guard_scan import GuardScanError

    with pytest.raises(GuardScanError):
        load_allowlist(tmp_path / "absent.txt")


def test_bypass_stale_allowlist_entry_is_reported(tmp_path: Path):
    from tests.foreign_payload_support import allowlist_problems

    package = _seed_package(tmp_path, "tuner/ok.py", "def run(payload):\n    return 1\n")
    allowlist = tmp_path / "allow.txt"
    allowlist.write_text("orchestra.tuner.gone verify_command\n")
    problems = allowlist_problems(package, {"verify_command": {"score"}}, allowlist)
    assert any("orchestra.tuner.gone verify_command" in problem for problem in problems)


def test_bypass_unlisted_foreign_read_is_reported(tmp_path: Path):
    from tests.foreign_payload_support import allowlist_problems

    package = _seed_package(
        tmp_path, "tuner/leak.py", "def run(payload):\n    return payload['verify_command']\n"
    )
    allowlist = tmp_path / "allow.txt"
    allowlist.write_text("")
    problems = allowlist_problems(package, {"verify_command": {"score"}}, allowlist)
    assert any("orchestra.tuner.leak verify_command" in problem for problem in problems)


def test_bypass_unparsable_module_fails_the_package_scan(tmp_path: Path):
    from tests.guard_scan import GuardScanError

    package = _seed_package(tmp_path, "tuner/broken.py", "def (:\n")
    with pytest.raises(GuardScanError):
        scan_package(package, {"verify_command": {"score"}})


def test_scan_package_missing_root_and_skipped_parts_fails_on_missing_component(tmp_path: Path):
    from tests.guard_scan import GuardScanError

    package = tmp_path / "orchestra"
    (package / "tuner").mkdir(parents=True)
    with pytest.raises(GuardScanError):
        scan_package(package, {"verify_command": {"score"}})

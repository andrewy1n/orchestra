from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.tuner.profiles.contract import Detection, Repository
from orchestra.tuner.profiles.go import GoDetector
from orchestra.tuner.profiles.rust import RustDetector

PACKAGE = '[package]\nname = "x"\n'
CLIPPY = "cargo clippy --workspace --all-targets -- -D warnings"


def _repository(root: Path, files: dict[str, str]) -> Repository:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return Repository(root, frozenset(files))


def _commands(detection: Detection) -> list[tuple[str, str, str]]:
    return [(check.directory, check.level, check.command) for check in detection.checks]


def test_a_rust_package_gets_the_standard_commands(tmp_path: Path) -> None:
    repository = _repository(tmp_path, {"Cargo.toml": PACKAGE})

    detection = RustDetector(has_clippy=lambda _: True).detect(repository, ("",))

    assert _commands(detection) == [
        ("", "commit", "cargo fmt --all --check"),
        ("", "commit", CLIPPY),
        ("", "phase-verify", "cargo test --workspace"),
    ]


def test_clippy_is_skipped_with_a_reason_when_not_installed(tmp_path: Path) -> None:
    repository = _repository(tmp_path, {"Cargo.toml": PACKAGE})

    detection = RustDetector(has_clippy=lambda _: False).detect(repository, ("",))

    assert CLIPPY not in [check.command for check in detection.checks]
    assert "clippy" in detection.skipped[0].reason


def test_workspace_members_are_covered_by_the_workspace_root(tmp_path: Path) -> None:
    repository = _repository(
        tmp_path,
        {
            "Cargo.toml": '[workspace]\nmembers = ["crates/*"]\nexclude = ["tools/x"]\n',
            "crates/a/Cargo.toml": PACKAGE,
            "tools/x/Cargo.toml": PACKAGE,
        },
    )

    detection = RustDetector(has_clippy=lambda _: True).detect(
        repository, ("", "crates/a", "tools/x")
    )

    assert sorted({check.directory for check in detection.checks}) == ["", "tools/x"]


def test_a_nested_workspace_gets_its_own_checks(tmp_path: Path) -> None:
    repository = _repository(
        tmp_path,
        {
            "Cargo.toml": "[workspace]\n",
            "fuzz/Cargo.toml": "[workspace]\n",
            "fuzz/a/Cargo.toml": PACKAGE,
        },
    )

    detection = RustDetector(has_clippy=lambda _: True).detect(repository, ("", "fuzz", "fuzz/a"))

    assert sorted({check.directory for check in detection.checks}) == ["", "fuzz"]


@pytest.mark.parametrize("entry", ["tools/x/", "./tools/x", "./tools/"])
def test_an_excluded_crate_is_matched_in_any_spelling(tmp_path: Path, entry: str) -> None:
    repository = _repository(
        tmp_path,
        {"Cargo.toml": f'[workspace]\nexclude = ["{entry}"]\n', "tools/x/Cargo.toml": PACKAGE},
    )

    detection = RustDetector(has_clippy=lambda _: True).detect(repository, ("", "tools/x"))

    assert sorted({check.directory for check in detection.checks}) == ["", "tools/x"]


def test_each_go_module_gets_the_standard_commands(tmp_path: Path) -> None:
    repository = _repository(tmp_path, {"a/go.mod": "", "b/go.mod": ""})

    detection = GoDetector().detect(repository, ("a", "b"))

    expected = [
        ("commit", 'out="$(gofmt -l .)" && test -z "$out"'),
        ("commit", "go vet ./..."),
        ("phase-verify", "go test ./..."),
    ]
    assert _commands(detection) == [
        (directory, level, command) for directory in ("a", "b") for level, command in expected
    ]

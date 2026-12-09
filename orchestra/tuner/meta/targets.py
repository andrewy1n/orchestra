"""Select the test files that exercise the changed source of a branch."""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from orchestra.tuner.meta.diff import ChangedFile

MAX_TEST_FILES = 40

_DOTTED = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")
_FROM_IMPORT = re.compile(r"^[ \t]*from[ \t]+([\w.]+)[ \t]+import[ \t]+(\([^)]*\)|[^\n]*)", re.M)
_SOURCE_ROOTS = ("src",)


@dataclass(frozen=True)
class TargetSelection:
    files: tuple[str, ...]
    dropped: int

    def describe(self) -> str:
        noun = "file" if len(self.files) == 1 else "files"
        text = f"{len(self.files)} test {noun} selected"
        if self.dropped:
            text += f", {self.dropped} more dropped by the {MAX_TEST_FILES}-file cap"
        return text


@dataclass(frozen=True)
class _Scan:
    dotted: frozenset[str]
    prefixes: frozenset[str]
    bases: frozenset[str]


def is_test_path(path: str) -> bool:
    pure = PurePosixPath(path)
    name = pure.name
    return (
        name == "conftest.py"
        or name.startswith("test_")
        or name.endswith("_test.py")
        or any(part in ("tests", "test") for part in pure.parts[:-1])
    )


def select_test_targets(
    root: Path,
    changes: Sequence[ChangedFile],
    source_paths: Sequence[str],
    *,
    limit: int = MAX_TEST_FILES,
    related_diffed_only: bool = False,
) -> TargetSelection:
    diffed = sorted(
        change.path
        for change in changes
        if change.status in ("A", "M")
        and change.path.endswith(".py")
        and is_test_path(change.path)
        and PurePosixPath(change.path).name != "conftest.py"
        and (root / change.path).is_file()
    )
    modules = {path: _module_names(path) for path in source_paths}
    stems = {path: _stem(path) for path in source_paths}
    if related_diffed_only:
        diffed = [path for path in diffed if _score(root, path, modules, stems)]
    scores: dict[str, int] = {}
    for candidate in _candidates(root, source_paths):
        if candidate in diffed:
            continue
        score = _score(root, candidate, modules, stems)
        if score:
            scores[candidate] = score
    ranked = sorted(scores, key=lambda path: (-scores[path], path))
    room = max(limit - len(diffed), 0)
    files = [*diffed[:limit], *ranked[:room]]
    dropped = len(diffed) + len(ranked) - len(files)
    return TargetSelection(tuple(files), dropped)


def _candidates(root: Path, source_paths: Sequence[str]) -> list[str]:
    directories: set[str] = set()
    for source in source_paths:
        for ancestor in PurePosixPath(source).parents:
            if ancestor == PurePosixPath("."):
                continue
            nested = (ancestor / "tests").as_posix()
            if (root / nested).is_dir():
                directories.add(nested)
            shared = f"tests/{ancestor.name}"
            if (root / shared).is_dir():
                directories.add(shared)
    found: set[str] = set()
    for directory in sorted(directories):
        for current, names, files in os.walk(root / directory):
            names[:] = [name for name in names if name != "__pycache__"]
            for file in files:
                relative = (Path(current) / file).relative_to(root).as_posix()
                if _is_test_file(relative):
                    found.add(relative)
    return sorted(found)


def _is_test_file(path: str) -> bool:
    name = PurePosixPath(path).name
    return name != "conftest.py" and (
        (name.startswith("test_") and name.endswith(".py")) or name.endswith("_test.py")
    )


def _module_names(path: str) -> frozenset[str]:
    parts = list(PurePosixPath(path).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    names: set[str] = {".".join(parts)} if parts else set()
    if len(parts) > 1 and parts[0] in _SOURCE_ROOTS:
        names.add(".".join(parts[1:]))
    return frozenset(names)


def _stem(path: str) -> str | None:
    stem = PurePosixPath(path).stem
    return None if stem == "__init__" else stem


def _score(
    root: Path,
    candidate: str,
    modules: dict[str, frozenset[str]],
    stems: dict[str, str | None],
) -> int:
    text = (root / candidate).read_text(encoding="utf-8", errors="replace")
    scan = _scan(text)
    name = PurePosixPath(candidate).stem
    score = 0
    for path, names in modules.items():
        stem = stems[path]
        by_name = stem is not None and any(
            name == prefix or name.startswith(f"{prefix}_")
            for prefix in (f"test_{stem}", f"test_meta_{stem}")
        )
        is_package = PurePosixPath(path).name == "__init__.py"
        if is_package:
            by_text = any(item in scan.bases or item in scan.dotted for item in names)
        else:
            by_text = any(item in scan.prefixes for item in names)
        if by_name or by_text:
            score += 1
    return score


def _scan(text: str) -> _Scan:
    dotted: set[str] = set(_DOTTED.findall(text))
    bases: set[str] = set()
    for base, body in _FROM_IMPORT.findall(text):
        bases.add(base)
        for item in body.strip("() \t\n").replace("\n", ",").split(","):
            imported = item.split("#")[0].split(" as ")[0].strip()
            if imported.isidentifier():
                dotted.add(f"{base}.{imported}")
    prefixes: set[str] = set()
    for token in dotted:
        parts = token.split(".")
        prefixes.update(".".join(parts[:size]) for size in range(1, len(parts) + 1))
    return _Scan(frozenset(dotted), frozenset(prefixes), frozenset(bases))

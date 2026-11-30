import ast
from collections.abc import Iterable, Iterator
from pathlib import Path


class GuardScanError(Exception):
    pass


DEFAULT_ROOTS: tuple[str, ...] = (
    ".github",
    "dashboard",
    "evals",
    "installer",
    "orchestra",
    "scripts",
)

SKIPPED_PARTS: frozenset[str] = frozenset(
    {".git", ".venv", ".worktrees", "node_modules", "__pycache__", ".claude"}
)

NOT_SCANNED: dict[str, str] = {
    "examples": "sample plugin package for third parties; not shipped as production code",
}


def scan_python(
    root: Path, roots: Iterable[str] = DEFAULT_ROOTS
) -> Iterator[tuple[Path, ast.Module]]:
    for folder in roots:
        base = root / folder
        if not base.is_dir():
            raise GuardScanError(f"scan root is not a directory: {folder}")
        for path in sorted(base.rglob("*.py")):
            relative = path.relative_to(root)
            if SKIPPED_PARTS.intersection(relative.parts):
                continue
            try:
                source = path.read_text(encoding="utf-8")
                tree = ast.parse(source, filename=str(relative))
            except SyntaxError as error:
                raise GuardScanError(f"{relative}:{error.lineno}: {error.msg}") from error
            except (OSError, UnicodeDecodeError) as error:
                raise GuardScanError(f"{relative}: cannot read: {error}") from error
            yield relative, tree


def load_entries(path: Path) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise GuardScanError(f"{path}: cannot read: {error}") from error
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def unmatched_entries(entries: Iterable[str], sites: Iterable[str]) -> list[str]:
    found = set(sites)
    return [entry for entry in entries if entry not in found]


def stale_not_scanned(not_scanned: Iterable[str], tracked_folders: Iterable[str]) -> list[str]:
    return unmatched_entries(not_scanned, tracked_folders)

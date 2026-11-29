import ast
import re
import subprocess
from pathlib import Path

from tests.guard_scan import DEFAULT_ROOTS, scan_python

ROOT = Path(__file__).resolve().parent.parent


def parse_map(packages: dict[str, str]) -> dict[str, list[str]]:
    return {package: modules.split() for package, modules in packages.items()}


def layout_problems(component: str, packages: dict[str, list[str]]) -> list[str]:
    base = ROOT / "orchestra" / component
    problems: list[str] = []
    for package, modules in packages.items():
        package_dir = base.joinpath(*package.split("."))
        parts = package.split(".")
        for depth in range(1, len(parts) + 1):
            init = base.joinpath(*parts[:depth]) / "__init__.py"
            if not init.is_file():
                problems.append(f"missing {init.relative_to(ROOT)}")
        for module in modules:
            new = package_dir / f"{module}.py"
            if not new.is_file():
                problems.append(f"missing {new.relative_to(ROOT)}")
            old = base / f"{module}.py"
            if old.exists():
                problems.append(f"remains {old.relative_to(ROOT)}")
    return problems


EXTRA_SCAN_DIRS = ("tests", "docs")
SCAN_DIRS = (*DEFAULT_ROOTS, *EXTRA_SCAN_DIRS)
SKIPPED_PARTS = {".worktrees", "__pycache__", "node_modules", ".venv"}
GUARD_TEST = "tests/test_layout_guards.py"


def moved_old_paths(maps: dict[str, list[dict[str, list[str]]]]) -> dict[str, list[str]]:
    moved: dict[str, list[str]] = {}
    for component, package_maps in maps.items():
        names = sorted(
            {m for packages in package_maps for modules in packages.values() for m in modules}
        )
        moved[component] = [
            name for name in names if not (ROOT / "orchestra" / component / name).is_dir()
        ]
    return moved


def old_path_leftovers(root: Path, moved: dict[str, list[str]]) -> list[str]:
    found = []
    for component, names in moved.items():
        for name in names:
            old = root / "orchestra" / component / f"{name}.py"
            if old.exists():
                found.append(old.relative_to(root).as_posix())
    return sorted(found)


def _skipped(relative: Path) -> bool:
    return bool(SKIPPED_PARTS & set(relative.parts)) or relative.as_posix() == GUARD_TEST


def _markdown_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for directory in SCAN_DIRS:
        base = root / directory
        if not base.is_dir():
            continue
        for path in base.rglob("*.md"):
            if path.is_file() and not _skipped(path.relative_to(root)):
                files.append(path)
    return files


def _python_trees(root: Path) -> list[tuple[Path, ast.Module]]:
    folders = [d for d in SCAN_DIRS if (root / d).is_dir()]
    return [(rel, tree) for rel, tree in scan_python(root, folders) if not _skipped(rel)]


def _py_imports(tree: ast.Module) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.append((node.lineno, node.module))
            found.extend((node.lineno, f"{node.module}.{alias.name}") for alias in node.names)
    return found


_MD_IMPORT = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import\s+(.+)|import\s+([\w.]+))")


def _md_imports(source: str) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for number, line in enumerate(source.splitlines(), 1):
        match = _MD_IMPORT.match(line)
        if not match:
            continue
        if match.group(3):
            found.append((number, match.group(3)))
        else:
            found.append((number, match.group(1)))
            names = re.findall(
                r"\w+",
                match.group(2).split(" as ")[0]
                if " as " not in match.group(2)
                else re.sub(r"\s+as\s+\w+", "", match.group(2)),
            )
            found.extend((number, f"{match.group(1)}.{n}") for n in names)
    return found


def old_path_imports(root: Path, moved: dict[str, list[str]]) -> list[str]:
    old = {f"orchestra.{component}.{name}" for component, names in moved.items() for name in names}
    sources = [(rel, _py_imports(tree)) for rel, tree in _python_trees(root)]
    for path in _markdown_files(root):
        text = path.read_text(encoding="utf-8", errors="replace")
        sources.append((path.relative_to(root), _md_imports(text)))
    hits: list[str] = []
    for rel, imports in sources:
        for number, dotted in imports:
            for target in old:
                if dotted == target or dotted.startswith(target + "."):
                    hits.append(f"{rel.as_posix()}:{number}: {target}")
                    break
    return sorted(set(hits))


ENTRY_POINT_GROUPS = frozenset({"orchestra.conductor.land", "orchestra.conductor.merge_evidence"})
TEXT_SCAN_EXCLUDED = ("evals/seeded_defects/cases/", GUARD_TEST)


def _tracked_text(root: Path) -> list[tuple[str, str]]:
    listing = subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True
    ).stdout
    files = []
    for name in sorted(listing.decode().split("\0")):
        if not name or any(name.startswith(prefix) for prefix in TEXT_SCAN_EXCLUDED):
            continue
        path = root / name
        if not path.is_file():
            continue
        data = path.read_bytes()
        if b"\0" in data:
            continue
        files.append((name, data.decode("utf-8", errors="replace")))
    return files


def old_path_text_hits(root: Path, moved: dict[str, list[str]]) -> list[str]:
    patterns = []
    for component, names in moved.items():
        for name in names:
            dotted = f"orchestra.{component}.{name}"
            if dotted in ENTRY_POINT_GROUPS:
                continue
            slash = f"orchestra/{component}/{name}.py"
            patterns.append((dotted, re.compile(re.escape(dotted) + r"(?!\w)")))
            patterns.append((slash, re.compile(re.escape(slash))))
    hits: set[str] = set()
    for name, text in _tracked_text(root):
        for number, line in enumerate(text.splitlines(), 1):
            for target, pattern in patterns:
                if pattern.search(line):
                    hits.add(f"{name}:{number}: {target}")
    return sorted(hits)

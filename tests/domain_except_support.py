import ast
import re
import tomllib
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from tests.guard_scan import DEFAULT_ROOTS, GuardScanError, load_entries, scan_python

MODULE_SCOPE = "<module>"
BARE = "<bare>"
BOUNDARY_FILE = Path(__file__).parent / "guards" / "boundary_modules.txt"
EXCEPTION_FILE = Path(__file__).parent / "guards" / "domain_except.toml"
CONTRACT_TYPES = frozenset({"StoreError", "RecordShapeError", "Exception", "BaseException", BARE})
HEADING = re.compile(r"^#{1,6}[ \t]+(.*?)[ \t#]*$")
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


@dataclass(frozen=True)
class HandlerIdentity:
    path: str
    name: str
    types: tuple[str, ...]
    index: int

    def __str__(self) -> str:
        return f"{self.path}::{self.name}::{','.join(self.types)}::{self.index}"


@dataclass(frozen=True)
class ExceptionEntry:
    path: str
    function: str
    catches: tuple[str, ...]
    index: int
    reason: str
    contract: str = ""

    def __str__(self) -> str:
        return f"{self.path}::{self.function}::{','.join(self.catches)}::{self.index}"

    @property
    def key(self) -> tuple[str, str, tuple[str, ...], int]:
        return self.path, self.function, self.catches, self.index


def caught_names(node: ast.expr | None) -> list[str]:
    if node is None:
        return [BARE]
    if isinstance(node, ast.Tuple):
        return [name for element in node.elts for name in caught_names(element)]
    if isinstance(node, ast.Attribute):
        return [node.attr]
    if isinstance(node, ast.Name):
        return [node.id]
    return [ast.unparse(node)]


def suppress_caught_names(node: ast.Call) -> list[str]:
    names: list[str] = []
    for arg in node.args:
        value = arg.value if isinstance(arg, ast.Starred) else arg
        names.extend(caught_names(value))
    return names or [BARE]


def suppress_bindings(tree: ast.AST) -> tuple[set[str], set[str]]:
    functions: set[str] = set()
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "contextlib":
                    modules.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == "contextlib" and node.level == 0:
            for alias in node.names:
                if alias.name == "suppress":
                    functions.add(alias.asname or alias.name)
    return functions, modules


def is_suppress_call(node: ast.Call, functions: set[str], modules: set[str]) -> bool:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id in functions
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "suppress"
        and isinstance(func.value, ast.Name)
        and func.value.id in modules
    )


def walk_handlers(node: ast.AST, scope: tuple[str, ...]) -> Iterator[tuple[str, ast.ExceptHandler]]:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, SCOPES):
            yield from walk_handlers(child, (*scope, child.name))
            continue
        if isinstance(child, ast.ExceptHandler):
            yield ".".join(scope) or MODULE_SCOPE, child
        yield from walk_handlers(child, scope)


def handlers_in(
    path: Path, tree: ast.Module
) -> Iterator[tuple[HandlerIdentity, int, ast.ExceptHandler]]:
    seen: Counter[tuple[str, tuple[str, ...]]] = Counter()
    for name, handler in sorted(walk_handlers(tree, ()), key=lambda item: item[1].lineno):
        types = tuple(sorted(caught_names(handler.type)))
        index = seen[(name, types)]
        seen[(name, types)] += 1
        yield HandlerIdentity(path.as_posix(), name, types, index), handler.lineno, handler


def walk_calls(node: ast.AST, scope: tuple[str, ...]) -> Iterator[tuple[str, ast.Call]]:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, SCOPES):
            yield from walk_calls(child, (*scope, child.name))
            continue
        if isinstance(child, ast.Call):
            yield ".".join(scope) or MODULE_SCOPE, child
        yield from walk_calls(child, scope)


def suppress_calls_in(
    path: Path, tree: ast.Module
) -> Iterator[tuple[HandlerIdentity, int, ast.Call]]:
    functions, modules = suppress_bindings(tree)
    seen: Counter[tuple[str, tuple[str, ...]]] = Counter()
    found = [
        (name, call)
        for name, call in walk_calls(tree, ())
        if is_suppress_call(call, functions, modules)
    ]
    for name, call in sorted(found, key=lambda item: item[1].lineno):
        types = tuple(sorted(suppress_caught_names(call)))
        index = seen[(name, types)]
        seen[(name, types)] += 1
        yield HandlerIdentity(path.as_posix(), name, types, index), call.lineno, call


def exits_early(node: ast.AST) -> bool:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, SCOPES):
            continue
        if isinstance(child, (ast.Return, ast.Continue, ast.Break)) or exits_early(child):
            return True
    return False


def ends_in_raise(handler: ast.ExceptHandler) -> bool:
    return isinstance(handler.body[-1], ast.Raise) and not exits_early(handler)


def glob_regex(glob: str) -> re.Pattern[str]:
    parts: list[str] = []
    index = 0
    while index < len(glob):
        if glob.startswith("**/", index):
            parts.append("(?:.*/)?")
            index += 3
        elif glob.startswith("**", index):
            parts.append(".*")
            index += 2
        elif glob[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif glob[index] == "?":
            parts.append("[^/]")
            index += 1
        else:
            parts.append(re.escape(glob[index]))
            index += 1
    return re.compile("".join(parts))


def load_boundaries(path: Path) -> list[str]:
    return load_entries(path)


def matching_modules(root: Path, globs: Sequence[str]) -> dict[str, list[str]]:
    patterns = {glob: glob_regex(glob) for glob in globs}
    modules = [path.as_posix() for path, _ in scan_python(root, DEFAULT_ROOTS)]
    return {
        glob: [module for module in modules if pattern.fullmatch(module)]
        for glob, pattern in patterns.items()
    }


def parse_entry(
    source: Path, position: int, table: object, *, kind: str = "handler"
) -> ExceptionEntry:
    label = f"{source}: {kind} #{position}"
    if not isinstance(table, dict):
        raise GuardScanError(f"{label}: not a table")
    path = table.get("path")
    function = table.get("function")
    catches = table.get("catches")
    index = table.get("index")
    reason = table.get("reason", "")
    contract = table.get("contract", "")
    for key, value in (("path", path), ("function", function), ("catches", catches)):
        if value is None:
            raise GuardScanError(f"{label}: missing key {key}")
    if index is None:
        raise GuardScanError(f"{label}: missing key index")
    if not isinstance(path, str) or not isinstance(function, str):
        raise GuardScanError(f"{label}: path and function must be strings")
    if not isinstance(catches, list) or not all(isinstance(name, str) for name in catches):
        raise GuardScanError(f"{label}: catches must be a list of strings")
    if not isinstance(index, int) or isinstance(index, bool):
        raise GuardScanError(f"{label}: index must be an integer")
    if not isinstance(reason, str) or not isinstance(contract, str):
        raise GuardScanError(f"{label}: reason and contract must be strings")
    return ExceptionEntry(
        path, function, tuple(sorted(str(name) for name in catches)), index, reason, contract
    )


def load_tables(path: Path, kind: str) -> list[ExceptionEntry]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise GuardScanError(f"cannot read {path}: {error}") from error
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise GuardScanError(f"invalid TOML in {path}: {error}") from error
    tables = data.get(kind, [])
    if not isinstance(tables, list):
        raise GuardScanError(f"{path}: {kind} must be an array of tables")
    entries = [
        parse_entry(path, position, table, kind=kind) for position, table in enumerate(tables)
    ]
    seen: set[tuple[str, str, tuple[str, ...], int]] = set()
    for entry in entries:
        if entry.key in seen:
            raise GuardScanError(f"{path}: duplicate entry {entry}")
        seen.add(entry.key)
    return entries


def load_exceptions(path: Path) -> list[ExceptionEntry]:
    return load_tables(path, "handler")


def load_suppresses(path: Path) -> list[ExceptionEntry]:
    return load_tables(path, "suppress")


def contract_findings(root: Path, entries: Sequence[ExceptionEntry]) -> list[str]:
    findings: list[str] = []
    headings: dict[str, set[str] | None] = {}
    for entry in entries:
        needed = CONTRACT_TYPES.intersection(entry.catches)
        if not needed:
            continue
        label = f"{entry.path}: {entry}"
        wanted = ", ".join(sorted(needed))
        doc, separator, heading = entry.contract.partition("#")
        if not entry.contract.strip():
            findings.append(f"{label}: catches {wanted}, needs contract = '<doc path>#<heading>'")
            continue
        if not separator or not doc or not heading.strip():
            findings.append(f"{label}: contract {entry.contract!r} is not '<doc path>#<heading>'")
            continue
        if doc not in headings:
            target = root / doc
            if target.is_file():
                try:
                    lines = target.read_text(encoding="utf-8").splitlines()
                except (OSError, UnicodeDecodeError) as error:
                    raise GuardScanError(f"{doc}: cannot read: {error}") from error
                headings[doc] = {m.group(1) for line in lines if (m := HEADING.match(line))}
            else:
                headings[doc] = None
        found = headings[doc]
        if found is None:
            findings.append(f"{label}: contract document {doc} does not exist")
        elif heading not in found:
            findings.append(f"{label}: contract heading {heading!r} not found in {doc}")
    return findings


def handler_findings(
    root: Path,
    scan_roots: Sequence[str],
    *,
    boundaries: Sequence[str] = (),
    exceptions: Sequence[ExceptionEntry] = (),
    suppresses: Sequence[ExceptionEntry] = (),
) -> list[str]:
    patterns = [glob_regex(glob) for glob in boundaries]
    listed = {entry.key: entry for entry in exceptions}
    listed_suppress = {entry.key: entry for entry in suppresses}
    matched: set[tuple[str, str, tuple[str, ...], int]] = set()
    matched_suppress: set[tuple[str, str, tuple[str, ...], int]] = set()
    findings: list[str] = []
    for path, tree in scan_python(root, scan_roots):
        if any(pattern.fullmatch(path.as_posix()) for pattern in patterns):
            continue
        for identity, line, handler in handlers_in(path, tree):
            key = (identity.path, identity.name, identity.types, identity.index)
            entry = listed.get(key)
            raises = ends_in_raise(handler)
            if entry is None:
                if not raises:
                    findings.append(
                        f"{identity.path}:{line}: {identity}: raise, or ask the user to add an entry "
                        "with a reason to the protected tests/guards/domain_except.toml"
                    )
                continue
            matched.add(key)
            if raises:
                findings.append(
                    f"{identity.path}:{line}: {identity}: entry is no longer needed, the handler ends "
                    "in raise; ask the user to remove it from the protected tests/guards/domain_except.toml"
                )
            elif not entry.reason.strip():
                findings.append(f"{identity.path}:{line}: {identity}: entry has an empty reason")
        for identity, line, _call in suppress_calls_in(path, tree):
            key = (identity.path, identity.name, identity.types, identity.index)
            entry = listed_suppress.get(key)
            if entry is None:
                findings.append(
                    f"{identity.path}:{line}: {identity}: raise, or ask the user to add an entry "
                    "with a reason to the protected tests/guards/domain_except.toml"
                )
                continue
            matched_suppress.add(key)
            if not entry.reason.strip():
                findings.append(f"{identity.path}:{line}: {identity}: entry has an empty reason")
    findings.extend(
        f"{entry.path}: {entry}: stale entry, no matching handler; ask the user to remove it "
        "from the protected tests/guards/domain_except.toml"
        for key, entry in listed.items()
        if key not in matched
    )
    findings.extend(
        f"{entry.path}: {entry}: stale entry, no matching suppress call; ask the user to remove it "
        "from the protected tests/guards/domain_except.toml"
        for key, entry in listed_suppress.items()
        if key not in matched_suppress
    )
    findings.extend(contract_findings(root, [*exceptions, *suppresses]))
    return sorted(findings)

import ast
import pkgutil
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from tests.guard_scan import GuardScanError, scan_python, unmatched_entries

REPO_ROOT = Path(__file__).resolve().parents[2]
SCAN_ROOTS = ("orchestra", "dashboard/backend")
PACKAGES = frozenset(root.partition("/")[0] for root in SCAN_ROOTS)
PARENT = "orchestra.tools.errors.OrchestraError"

EXEMPT: dict[str, str] = {
    "orchestra.canon.replica_process._PipeClosed": (
        "marks a closed pipe; the only caller turns it into StoreError"
    ),
    "orchestra.canon.sync._RollbackSync": (
        "rolls an invalid schema sync back; the same function suppresses it"
    ),
    "orchestra.conductor.verification.levels.plugin_run.PluginTimeout": (
        "BaseException, so plugin code that catches Exception cannot swallow the timeout signal"
    ),
    "orchestra.conductor.verification.levels.worker._Cancelled": (
        "BaseException, so check code that catches Exception cannot swallow the cancel signal"
    ),
    "orchestra.stage.deliver.worker._Cancelled": (
        "BaseException, so delivery code that catches Exception cannot swallow the cancel signal"
    ),
}

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


@dataclass(frozen=True)
class ClassSite:
    path: Path
    line: int
    scope: str
    bases: tuple[ast.expr, ...]


@dataclass
class Index:
    classes: dict[str, list[ClassSite]] = field(default_factory=dict)
    aliases: dict[str, str] = field(default_factory=dict)
    assigned: dict[str, tuple[str, ast.expr]] = field(default_factory=dict)


def module_name(path: Path) -> str:
    parts = path.with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def import_source(node: ast.ImportFrom, path: Path) -> str:
    if node.level == 0:
        return node.module or ""
    package = path.parent.parts
    kept = package[: len(package) - node.level + 1]
    return ".".join((*kept, node.module) if node.module else kept)


def index_scope(index: Index, path: Path, scope: str, body: Sequence[ast.AST]) -> None:
    for node in body:
        if isinstance(node, ast.ClassDef):
            name = f"{scope}.{node.name}"
            index.classes.setdefault(name, []).append(
                ClassSite(path, node.lineno, scope, tuple(node.bases))
            )
            index_scope(index, path, name, node.body)
        elif isinstance(node, FUNCTIONS):
            index_scope(index, path, f"{scope}.{node.name}", node.body)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.partition(".")[0]
                index.aliases[f"{scope}.{bound}"] = alias.name if alias.asname else bound
        elif isinstance(node, ast.ImportFrom):
            source = import_source(node, path)
            for alias in node.names:
                name = f"{scope}.{alias.asname or alias.name}"
                if name != f"{source}.{alias.name}":
                    index.aliases[name] = f"{source}.{alias.name}"
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    index.assigned[f"{scope}.{target.id}"] = (scope, node.value)
        elif not isinstance(node, ast.expr):
            index_scope(index, path, scope, list(ast.iter_child_nodes(node)))


def build_index(root: Path) -> Index:
    index = Index()
    for path, tree in scan_python(root, SCAN_ROOTS):
        index_scope(index, path, module_name(path), tree.body)
    return index


def canonical(index: Index, name: str, seen: frozenset[str] = frozenset()) -> str:
    if name in seen:
        raise GuardScanError(f"circular name: {name}")
    if name in index.classes:
        return name
    seen |= {name}
    head, tail = name, ""
    while head:
        if head in index.aliases:
            return canonical(index, index.aliases[head] + tail, seen)
        if head in index.assigned:
            scope, value = index.assigned[head]
            return canonical(index, base_name(index, scope, value) + tail, seen)
        head, _, last = head.rpartition(".")
        tail = f".{last}{tail}"
    return name


def base_name(index: Index, scope: str, node: ast.expr) -> str:
    if isinstance(node, ast.Subscript):
        return base_name(index, scope, node.value)
    if isinstance(node, ast.Attribute):
        return f"{base_name(index, scope, node.value)}.{node.attr}"
    if not isinstance(node, ast.Name):
        raise GuardScanError(f"cannot resolve base {ast.unparse(node)!r}")
    while scope:
        name = f"{scope}.{node.id}"
        if name in index.classes or name in index.aliases or name in index.assigned:
            return name
        scope = scope.rpartition(".")[0]
    return f"builtins.{node.id}"


def is_external_exception(name: str) -> bool:
    if name.partition(".")[0] in PACKAGES:
        raise GuardScanError(f"cannot resolve base {name!r}")
    try:
        found: object = pkgutil.resolve_name(name)
    except (ImportError, AttributeError, ValueError) as error:
        raise GuardScanError(f"cannot resolve base {name!r}: {error}") from error
    return isinstance(found, type) and issubclass(found, BaseException)


def ancestors(index: Index, name: str, sites: Sequence[ClassSite]) -> Iterator[str]:
    pending = [(site.scope, base) for site in sites for base in site.bases]
    seen: set[str] = set()
    while pending:
        scope, base = pending.pop()
        found = canonical(index, base_name(index, scope, base))
        if found == name:
            raise GuardScanError(f"cannot resolve base {ast.unparse(base)!r}: it names the class")
        if found in seen:
            continue
        seen.add(found)
        yield found
        for site in index.classes.get(found, []):
            pending.extend((site.scope, child) for child in site.bases)


def error_class_findings(root: Path, exempt: Mapping[str, str]) -> list[str]:
    index = build_index(root)
    findings: list[str] = []
    outside: set[str] = set()
    for name, all_sites in index.classes.items():
        if name == PARENT:
            continue
        for site in all_sites:
            where = f"{site.path}:{site.line}: {name}"
            try:
                parents = list(ancestors(index, name, [site]))
                is_exception = any(
                    is_external_exception(parent)
                    for parent in parents
                    if parent not in index.classes
                )
            except GuardScanError as error:
                findings.append(f"{where}: {error}")
                continue
            if not is_exception or PARENT in parents:
                continue
            outside.add(name)
            if name not in exempt:
                findings.append(
                    f"{where}: does not descend from {PARENT}; add it as the first base "
                    "and keep the builtin base after it"
                )
            elif not exempt[name].strip():
                findings.append(f"{where}: exemption has an empty reason")
    findings.extend(
        f"{name}: stale exemption, no such exception class outside {PARENT}"
        for name in unmatched_entries(exempt, outside)
    )
    return sorted(findings)


def seed(root: Path, files: Mapping[str, str]) -> Path:
    (root / "dashboard" / "backend").mkdir(parents=True)
    tools = root / "orchestra" / "tools"
    tools.mkdir(parents=True)
    (tools / "errors.py").write_text(
        "class OrchestraError(Exception):\n    pass\n", encoding="utf-8"
    )
    for name, source in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")
    return root


def flagged(findings: Sequence[str]) -> list[str]:
    pattern = re.compile(r"^\S+:\d+: (\S+): does not descend from ")
    matches = [pattern.match(line) for line in findings]
    assert all(matches), findings
    return [match.group(1) for match in matches if match]


def test_every_exception_class_descends_from_orchestra_error() -> None:
    assert error_class_findings(REPO_ROOT, EXEMPT) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("class Bad(Exception):\n    pass\n", id="exception"),
        pytest.param("class Bad(ValueError):\n    pass\n", id="value_error"),
        pytest.param("class Bad(BaseException):\n    pass\n", id="base_exception"),
        pytest.param("import builtins\nclass Bad(builtins.OSError): ...\n", id="builtins_module"),
        pytest.param(
            "from json import JSONDecodeError as Quiet\nclass Bad(Quiet): ...\n",
            id="library_alias",
        ),
        pytest.param(
            "import subprocess as sp\nclass Bad(sp.CalledProcessError): ...\n",
            id="library_module_alias",
        ),
        pytest.param("Quiet = RuntimeError\nclass Bad(Quiet): ...\n", id="assigned_alias"),
        pytest.param("if True:\n    class Bad(ValueError): ...\n", id="conditional"),
        pytest.param(
            "class OrchestraError(Exception): ...\nclass Bad(OrchestraError): ...\n",
            id="same_name_elsewhere",
        ),
        pytest.param(
            "class Mixin: ...\nclass Bad(Mixin, KeyError): ...\n",
            id="second_base",
        ),
    ],
)
@pytest.mark.parametrize("path", ["orchestra/pkg/mod.py", "dashboard/backend/mod.py"])
def test_planted_exception_outside_the_parent_fails(tmp_path: Path, path: str, source: str) -> None:
    root = seed(tmp_path, {path: source})
    module = module_name(Path(path))
    assert f"{module}.Bad" in flagged(error_class_findings(root, {}))


def test_planted_exception_inside_a_function_or_class_fails(tmp_path: Path) -> None:
    source = (
        "def load():\n"
        "    from json import JSONDecodeError as Quiet\n"
        "    class Bad(Quiet): ...\n"
        "class Outer:\n"
        "    class Worse(ValueError): ...\n"
    )
    root = seed(tmp_path, {"orchestra/mod.py": source})
    assert flagged(error_class_findings(root, {})) == [
        "orchestra.mod.load.Bad",
        "orchestra.mod.Outer.Worse",
    ]


def test_planted_exception_with_an_unconverted_base_in_another_module_fails(
    tmp_path: Path,
) -> None:
    root = seed(
        tmp_path,
        {
            "orchestra/base.py": "class Plain(ValueError): ...\n",
            "orchestra/pkg/__init__.py": "from ..base import Plain as Renamed\n",
            "orchestra/pkg/mod.py": "from orchestra import pkg\nclass Bad(pkg.Renamed): ...\n",
        },
    )
    assert flagged(error_class_findings(root, {})) == [
        "orchestra.base.Plain",
        "orchestra.pkg.mod.Bad",
    ]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "from orchestra.tools.errors import OrchestraError\n"
            "class Good(OrchestraError, ValueError): ...\n",
            id="direct",
        ),
        pytest.param(
            "from orchestra.tools.errors import OrchestraError as Parent\nclass Good(Parent): ...\n",
            id="renamed",
        ),
        pytest.param(
            "from ..tools import errors\nclass Good(errors.OrchestraError): ...\n",
            id="relative_module",
        ),
        pytest.param(
            "import orchestra.tools.errors\nclass Good(orchestra.tools.errors.OrchestraError): ...\n",
            id="dotted",
        ),
        pytest.param(
            "from orchestra.pkg import Shared\nclass Good(Shared): ...\n",
            id="through_a_reexported_class",
        ),
        pytest.param(
            "from orchestra import pkg\nclass Good(pkg.base.Base): ...\n",
            id="through_a_submodule",
        ),
    ],
)
def test_exception_that_descends_through_an_import_passes(tmp_path: Path, source: str) -> None:
    root = seed(
        tmp_path,
        {
            "orchestra/pkg/__init__.py": (
                "from orchestra.pkg import base\nfrom orchestra.pkg.base import Base as Shared\n"
            ),
            "orchestra/pkg/base.py": (
                "from orchestra.tools.errors import OrchestraError\n"
                "class Base(OrchestraError, RuntimeError): ...\n"
            ),
            "orchestra/pkg/mod.py": source,
        },
    )
    assert error_class_findings(root, {}) == []


def test_class_that_is_not_an_exception_passes(tmp_path: Path) -> None:
    source = (
        "from typing import Generic, Protocol, TypedDict, TypeVar\n"
        "T = TypeVar('T')\n"
        "class SessionError(TypedDict): ...\n"
        "class Reader(Protocol[T]): ...\n"
        "class Box(Generic[T]): ...\n"
        "class Plain: ...\n"
    )
    root = seed(tmp_path, {"orchestra/mod.py": source})
    assert error_class_findings(root, {}) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "from orchestra.gone import Lost\nclass Bad(Lost): ...\n", id="missing_module"
        ),
        pytest.param("from orchestra.tools.errors import Lost\nclass Bad(Lost): ...\n", id="name"),
        pytest.param("class Bad(Lost): ...\n", id="undefined"),
        pytest.param("class Bad(make_base()): ...\n", id="call"),
        pytest.param(
            "from json import JSONDecodeError as Bad\nclass Bad(Bad): ...\n", id="own_name"
        ),
    ],
)
def test_base_that_cannot_be_resolved_fails(tmp_path: Path, source: str) -> None:
    root = seed(tmp_path, {"orchestra/mod.py": source})
    found = error_class_findings(root, {})
    assert len(found) == 1
    assert "orchestra.mod.Bad: cannot resolve base" in found[0]


def test_exempt_exception_passes_only_with_a_reason(tmp_path: Path) -> None:
    root = seed(tmp_path, {"orchestra/mod.py": "class _Stop(Exception): ...\n"})
    assert error_class_findings(root, {"orchestra.mod._Stop": "private control flow"}) == []
    found = error_class_findings(root, {"orchestra.mod._Stop": " "})
    assert len(found) == 1
    assert "empty reason" in found[0]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("", id="class_removed"),
        pytest.param("class _Stop: ...\n", id="no_longer_an_exception"),
        pytest.param(
            "from orchestra.tools.errors import OrchestraError\nclass _Stop(OrchestraError): ...\n",
            id="converted",
        ),
    ],
)
def test_stale_exemption_fails(tmp_path: Path, source: str) -> None:
    root = seed(tmp_path, {"orchestra/mod.py": source})
    found = error_class_findings(root, {"orchestra.mod._Stop": "private control flow"})
    assert len(found) == 1
    assert "orchestra.mod._Stop: stale exemption" in found[0]

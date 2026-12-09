"""Test churn and hygiene audit of `base...head` (meta-verifier M2)."""

from __future__ import annotations

import ast
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import PurePosixPath

from orchestra.canon.project_config import ProjectConfig
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.tools import Git
from orchestra.tools.errors import ToolError
from orchestra.tuner.authoring.lint import has_outcome_signal
from orchestra.tuner.meta.diff import ChangedFile, changed_files, hunks
from orchestra.tuner.meta.output import outcome
from orchestra.tuner.plugins.api import PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult

PLUGIN_ID = "meta-test-churn"
MOCK_THRESHOLD = 3
PAYLOAD_KEYS = ("deleted_tests", "new_skips", "no_assert_tests", "mock_heavy_tests")

_FuncDef = ast.FunctionDef | ast.AsyncFunctionDef
_TestDef = _FuncDef | ast.ClassDef
_SKIP_MARKERS = frozenset(
    {
        "pytest.skip",
        "pytest.xfail",
        "pytest.mark.skip",
        "pytest.mark.skipif",
        "pytest.mark.xfail",
        "mark.skip",
        "mark.skipif",
        "mark.xfail",
    }
)
_PATCH_ROOTS = frozenset({"patch", "mock", "unittest"})
_MONKEYPATCH_NAMES = frozenset({"monkeypatch", "mp"})


class ChurnAuditPlugin:
    plugin_id: str = PLUGIN_ID

    def validate_config(self, config: ProjectConfig) -> None:
        del config

    def execution_definition(self, config: ProjectConfig) -> JsonObject:
        del config
        return {"churn_contract": 1, "mock_threshold": MOCK_THRESHOLD}

    def run(self, config: ProjectConfig, context: PluginContext) -> TechniqueResult:
        del config
        try:
            return _audit(context)
        except ToolError as error:
            return outcome("error", PLUGIN_ID, context, f"git failed: {error}")

    def validate_result(self, result: TechniqueResult) -> None:
        if result.verdict == "skip":
            if not isinstance(result.output.get("reason"), str):
                raise ValueError("meta-test-churn skip must carry a reason")
            return
        if result.verdict not in ("pass", "fail"):
            return
        found = False
        for key in PAYLOAD_KEYS:
            items = result.output.get(key)
            if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
                raise ValueError(f"meta-test-churn output {key} must be a list of strings")
            found = found or bool(items)
        if found != (result.verdict == "fail"):
            raise ValueError("meta-test-churn verdict does not match its findings")


@dataclass(frozen=True)
class _FileView:
    path: str
    status: str
    base: dict[str, _TestDef]
    head: dict[str, _TestDef]
    head_tree: ast.Module | None
    head_source: str


def is_test_path(path: str) -> bool:
    pure = PurePosixPath(path)
    if pure.suffix != ".py":
        return False
    return (
        pure.parts[0] == "tests" or pure.name.endswith("_test.py") or pure.name.startswith("test_")
    )


def _audit(context: PluginContext) -> TechniqueResult:
    root, base, head = context.root, context.base_revision, context.phase_head
    all_files = changed_files(root, base, head)
    test_files = tuple(item for item in all_files if is_test_path(item.path))
    if not test_files:
        return _skipped(context)
    git = Git(root)
    fork = git.merge_base(base, head)
    views = [_view(git, fork, head, item) for item in test_files]

    base_ids = {name for view in views for name in view.base}
    head_ids = {name for view in views for name in view.head}
    deleted = sorted(
        f"{view.path}::{name}" for view in views for name in view.base if name not in head_ids
    )
    new_skips = _new_skips(context, views)
    no_assert: list[str] = []
    mock_heavy: list[str] = []
    modules = _changed_modules(all_files)
    for view in views:
        imports = _imports(view.head_tree) if view.head_tree is not None else {}
        for name, node in view.head.items():
            if name in base_ids or not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            if not has_outcome_signal(node):
                no_assert.append(f"{view.path}::{name}")
            hits = _patched_modules(node, imports, modules)
            if len(hits) >= MOCK_THRESHOLD:
                mock_heavy.append(
                    f"{view.path}::{name}: {len(hits)} patches of changed modules "
                    f"({', '.join(sorted(set(hits)))})"
                )
    payload = _payload(deleted, new_skips, sorted(no_assert), sorted(mock_heavy))
    findings = sum(len(items) for items in (deleted, new_skips, no_assert, mock_heavy))
    if findings == 0:
        return outcome("pass", PLUGIN_ID, context, "no test churn findings", payload)
    summary = (
        f"{len(deleted)} deleted, {len(new_skips)} new skips, "
        f"{len(no_assert)} without assertions, {len(mock_heavy)} mock-heavy"
    )
    return outcome("fail", PLUGIN_ID, context, summary, payload)


def _skipped(context: PluginContext) -> TechniqueResult:
    payload = _payload([], [], [], [])
    payload["reason"] = "no test diff"
    return outcome("skip", PLUGIN_ID, context, "no test diff", payload)


def _payload(
    deleted: list[str], skips: list[str], no_assert: list[str], mock_heavy: list[str]
) -> JsonObject:
    payload: JsonObject = {}
    for key, items in zip(PAYLOAD_KEYS, (deleted, skips, no_assert, mock_heavy), strict=True):
        values: list[JsonValue] = [item for item in items]
        payload[key] = values
    return payload


def _view(git: Git, fork: str, head: str, item: ChangedFile) -> _FileView:
    base_source = "" if item.status == "A" else _show(git, fork, item.path)
    head_source = "" if item.status == "D" else _show(git, head, item.path)
    head_tree = _parse(head_source) if item.status != "D" else None
    base_tree = _parse(base_source)
    return _FileView(
        path=item.path,
        status=item.status,
        base=_collect(base_tree),
        head=_collect(head_tree),
        head_tree=head_tree,
        head_source=head_source,
    )


def _show(git: Git, revision: str, path: str) -> str:
    result = git.run("show", f"{revision}:{path}")
    if result.returncode != 0:
        raise ToolError(
            f"git show {revision}:{path} failed with code {result.returncode}",
            ["git", "show"],
            result.returncode,
            result.stderr,
        )
    return result.stdout


def _parse(source: str) -> ast.Module | None:
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError):
        return None


def _collect(tree: ast.Module | None) -> dict[str, _TestDef]:
    found: dict[str, _TestDef] = {}
    if tree is None:
        return found
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            if node.name.startswith("test_"):
                found[node.name] = node
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            found[node.name] = node
            for item in node.body:
                if isinstance(
                    item, ast.FunctionDef | ast.AsyncFunctionDef
                ) and item.name.startswith("test_"):
                    found[f"{node.name}::{item.name}"] = item
    return found


def _new_skips(context: PluginContext, views: list[_FileView]) -> list[str]:
    candidates = [view for view in views if view.status != "D" and view.head_tree is not None]
    if not candidates:
        return []
    owner: dict[str, dict[int, int]] = {}
    credits: dict[str, list[Counter[str]]] = {}
    for hunk in hunks(
        context.root, context.base_revision, context.phase_head, [v.path for v in candidates]
    ):
        removed = "\n".join(hunk.removed)
        remaining = Counter(
            {
                marker: len(re.findall(rf"{re.escape(marker)}\b", removed))
                for marker in _SKIP_MARKERS
            }
        )
        credits.setdefault(hunk.path, []).append(remaining)
        for added in hunk.added:
            owner.setdefault(hunk.path, {})[added.line] = len(credits[hunk.path]) - 1
    found: set[tuple[str, int, str]] = set()
    for view in candidates:
        tree = view.head_tree
        if tree is None:
            continue
        source_lines = view.head_source.splitlines()
        markers = sorted(
            (node.lineno, marker)
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and (marker := _dotted(node)) in _SKIP_MARKERS
            and node.lineno in owner.get(view.path, {})
        )
        for line, marker in markers:
            remaining = credits[view.path][owner[view.path][line]]
            if remaining[marker] > 0:
                remaining[marker] -= 1
                continue
            found.add((view.path, line, source_lines[line - 1].strip()))
    return [f"{path}:{line}: {text}" for path, line, text in sorted(found)]


def _dotted(node: ast.expr) -> str | None:
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
        return ".".join(reversed(parts))
    return None


def _changed_modules(files: tuple[ChangedFile, ...]) -> tuple[str, ...]:
    modules: set[str] = set()
    for item in files:
        if item.status == "D" or is_test_path(item.path):
            continue
        pure = PurePosixPath(item.path)
        if pure.suffix != ".py":
            continue
        parts = list(pure.with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        if not parts:
            continue
        modules.add(".".join(parts))
        if parts[0] == "src" and len(parts) > 1:
            modules.add(".".join(parts[1:]))
    return tuple(sorted(modules))


def _imports(tree: ast.Module) -> dict[str, str]:
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname is not None:
                    names[alias.asname] = alias.name
                else:
                    root_name = alias.name.split(".")[0]
                    names[root_name] = root_name
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for alias in node.names:
                names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return names


def _patched_modules(
    node: _FuncDef, imports: dict[str, str], modules: tuple[str, ...]
) -> list[str]:
    hits: list[str] = []
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        target = _patch_target(child, imports)
        if target is None:
            continue
        for module in modules:
            if target == module or target.startswith(f"{module}."):
                hits.append(module)
                break
    return hits


def _patch_target(call: ast.Call, imports: dict[str, str]) -> str | None:
    name = _dotted(call.func)
    if name is None or not call.args:
        return None
    parts = name.split(".")
    is_setattr = len(parts) >= 2 and parts[-1] == "setattr" and parts[-2] in _MONKEYPATCH_NAMES
    is_patch = parts[0] in _PATCH_ROOTS and (
        parts[-1] == "patch" or parts[-2:] == ["patch", "object"]
    )
    if not (is_setattr or is_patch):
        return None
    first = call.args[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return first.value
    reference = _dotted(first)
    if reference is None:
        return None
    head, _, rest = reference.partition(".")
    resolved = imports.get(head)
    if resolved is None:
        return None
    return f"{resolved}.{rest}" if rest else resolved

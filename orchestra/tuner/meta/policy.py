"""Python type and lint policy comparison shared by the CI guard and the meta-verifiers.

Standard library only: `scripts/check_lint_config.py` imports this module under a bare `python3`.
"""

from __future__ import annotations

import io
import re
import tokenize
import tomllib
from collections.abc import Callable, Collection
from pathlib import PurePosixPath
from typing import TypeGuard

_MODES = {"off": 0, "basic": 1, "standard": 2, "strict": 3, "recommended": 4, "all": 5}
_SEVERITIES = {"none": 0, "off": 0, "information": 1, "warning": 2, "error": 3}
# SIM105 rewrites try/except/pass into contextlib.suppress, so ignoring it hides nothing.
_IGNORABLE_RULES = {"SIM105"}
_MINIMUM_PYTHON = re.compile(r">=\s*(\d+\.\d+)")
_SUPPRESSIONS = re.compile(
    r"#\s*(?:pyright:\s*(?:ignore(?!\[)|(?:basic|standard|off)\b|report[\w.]+\s*=\s*(?:false|off|none)\b)|(?:ruff:\s*)?noqa(?:\s*:\s*)?(?:\s+#.*)?$)",
    re.IGNORECASE,
)


def _is_table(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict) and all(
        isinstance(key, str)
        for key in value  # pyright: ignore[reportUnknownVariableType]  # TOML keys are dynamic until validated.
    )


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _nested(value: dict[str, object], *keys: str) -> object | None:
    current: object = value
    for key in keys:
        if not _is_table(current):
            return None
        current = current.get(key)
    return current


def pytest_ini_option(text: str, name: str) -> list[str] | None:
    """Read a list option, returning None when the pytest INI table is absent."""
    options = _nested(parse_toml(text), "tool", "pytest", "ini_options")
    if not _is_table(options):
        return None
    value = options.get(name)
    if isinstance(value, str):
        return value.split()
    if _is_list(value):
        return [item for item in value if isinstance(item, str)]
    return []


def _strings(value: object) -> set[str] | None:
    if not _is_list(value):
        return None
    strings: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            return None
        strings.add(item)
    return strings


def _flatten(
    value: dict[str, object], prefix: tuple[str, ...] = ()
) -> dict[tuple[str, ...], object]:
    flattened: dict[tuple[str, ...], object] = {}
    for key, child in value.items():
        path = (*prefix, key)
        if _is_table(child):
            flattened.update(_flatten(child, path))
        else:
            flattened[path] = child
    return flattened


def compare_sections(
    base: dict[str, object], candidate: dict[str, object], *, require_policy: bool = True
) -> list[str]:
    base_tools = _nested(base, "tool")
    candidate_tools = _nested(candidate, "tool")
    if not _is_table(base_tools) or not _is_table(candidate_tools):
        if not require_policy and not _is_table(base_tools):
            return []
        return ["pyproject.toml must define tool sections in both revisions"]
    failures: list[str] = []
    if require_policy or "basedpyright" in base_tools:
        failures.extend(
            _compare_basedpyright(base_tools, candidate_tools, _minimum_python(candidate))
        )
    if require_policy or "ruff" in base_tools:
        failures.extend(_compare_ruff(base_tools, candidate_tools))
    return failures


def _minimum_python(config: dict[str, object]) -> str | None:
    required = _nested(config, "project", "requires-python")
    found = _MINIMUM_PYTHON.fullmatch(required) if isinstance(required, str) else None
    return None if found is None else found[1]


def _compare_basedpyright(
    base_tools: dict[str, object],
    candidate_tools: dict[str, object],
    minimum_python: str | None,
) -> list[str]:
    failures: list[str] = []
    base_pyright = base_tools.get("basedpyright")
    candidate_pyright = candidate_tools.get("basedpyright")
    if not _is_table(base_pyright) or not _is_table(candidate_pyright):
        failures.append("[tool.basedpyright] must exist in both revisions")
    else:
        base_mode = base_pyright.get("typeCheckingMode")
        candidate_mode = candidate_pyright.get("typeCheckingMode")
        if isinstance(base_mode, str) and (
            not isinstance(candidate_mode, str)
            or _MODES.get(candidate_mode, -1) < _MODES.get(base_mode, -1)
        ):
            failures.append("[tool.basedpyright].typeCheckingMode is weaker")

        for key in ("strict", "include"):
            before = _strings(base_pyright.get(key))
            after = _strings(candidate_pyright.get(key))
            if before is not None and (after is None or not before <= after):
                failures.append(f"[tool.basedpyright].{key} removes protected paths")

        report_keys = {
            key
            for key in base_pyright.keys() | candidate_pyright.keys()
            if key.startswith("report")
        }
        for key in sorted(report_keys):
            before = base_pyright.get(key)
            after = candidate_pyright.get(key)
            if before is None:
                if after != "error":
                    failures.append(f"[tool.basedpyright].{key} is weaker than the default")
            elif after is None:
                failures.append(f"[tool.basedpyright].{key} was removed")
            elif not isinstance(before, str) or not isinstance(after, str):
                if before != after:
                    failures.append(f"[tool.basedpyright].{key} changed")
            elif _SEVERITIES.get(after, -1) < _SEVERITIES.get(before, -1):
                failures.append(f"[tool.basedpyright].{key} is weaker")

        before_exclude = _strings(base_pyright.get("exclude", []))
        after_exclude = _strings(candidate_pyright.get("exclude", []))
        if before_exclude is None or after_exclude is None:
            failures.append("[tool.basedpyright].exclude must be a string list")
        elif not after_exclude <= before_exclude:
            failures.append("[tool.basedpyright].exclude adds excluded paths")

        checked_python = candidate_pyright.get("pythonVersion")
        if checked_python != base_pyright.get("pythonVersion") and (
            checked_python is None or checked_python != minimum_python
        ):
            failures.append(
                "[tool.basedpyright].pythonVersion must be the minimum of requires-python"
            )

        known_pyright = {"typeCheckingMode", "strict", "include", "exclude", "pythonVersion"}
        known_pyright.update(key for key in base_pyright if key.startswith("report"))
        known_pyright.update(key for key in candidate_pyright if key.startswith("report"))
        failures.extend(
            _compare_unknown_fields(
                base_pyright, candidate_pyright, known_pyright, "[tool.basedpyright]"
            )
        )
    return failures


def _compare_ruff(base_tools: dict[str, object], candidate_tools: dict[str, object]) -> list[str]:
    failures: list[str] = []
    base_ruff = base_tools.get("ruff")
    candidate_ruff = candidate_tools.get("ruff")
    if not _is_table(base_ruff) or not _is_table(candidate_ruff):
        failures.append("[tool.ruff] must exist in both revisions")
    else:
        base_lint = base_ruff.get("lint", {})
        candidate_lint = candidate_ruff.get("lint", {})
        if not _is_table(base_lint) or not _is_table(candidate_lint):
            failures.append("[tool.ruff.lint] must be a table")
            base_lint = {}
            candidate_lint = {}

        before_select = (_strings(base_lint.get("select")) or set()) | (
            _strings(base_lint.get("extend-select")) or set()
        )
        after_select = (_strings(candidate_lint.get("select")) or set()) | (
            _strings(candidate_lint.get("extend-select")) or set()
        )
        if not before_select <= after_select:
            failures.append("[tool.ruff.lint] removes selected rules")

        before_ignore = (_strings(base_lint.get("ignore")) or set()) | (
            _strings(base_lint.get("extend-ignore")) or set()
        )
        after_ignore = (_strings(candidate_lint.get("ignore")) or set()) | (
            _strings(candidate_lint.get("extend-ignore")) or set()
        )
        if not after_ignore - _IGNORABLE_RULES <= before_ignore:
            failures.append("[tool.ruff.lint] adds ignored rules")

        before_length = base_ruff.get("line-length")
        after_length = candidate_ruff.get("line-length")
        if (
            isinstance(before_length, int)
            and isinstance(after_length, int)
            and after_length > before_length
        ):
            failures.append("[tool.ruff].line-length is longer")

        for key in ("exclude", "extend-exclude"):
            before = _strings(base_ruff.get(key)) or set()
            after = _strings(candidate_ruff.get(key)) or set()
            if not after <= before:
                failures.append(f"[tool.ruff].{key} adds excluded paths")

        before_file_ignores = base_lint.get("per-file-ignores", {})
        after_file_ignores = candidate_lint.get("per-file-ignores", {})
        if _is_table(before_file_ignores) and _is_table(after_file_ignores):
            for pattern, ignored in after_file_ignores.items():
                base_ignored = _strings(before_file_ignores.get(pattern))
                candidate_ignored = _strings(ignored)
                if (
                    base_ignored is None
                    or candidate_ignored is None
                    or not candidate_ignored <= base_ignored
                ):
                    failures.append(f"[tool.ruff.lint].per-file-ignores weakens {pattern}")

        known_ruff = {"line-length", "exclude", "extend-exclude", "lint"}
        failures.extend(
            _compare_unknown_fields(base_ruff, candidate_ruff, known_ruff, "[tool.ruff]")
        )
        known_lint = {"select", "extend-select", "ignore", "extend-ignore", "per-file-ignores"}
        failures.extend(
            _compare_unknown_fields(base_lint, candidate_lint, known_lint, "[tool.ruff.lint]")
        )

    return failures


def _compare_unknown_fields(
    base: dict[str, object],
    candidate: dict[str, object],
    known: set[str],
    label: str,
) -> list[str]:
    failures: list[str] = []
    base_flat = _flatten({key: value for key, value in base.items() if key not in known})
    candidate_flat = _flatten({key: value for key, value in candidate.items() if key not in known})
    for path in sorted(base_flat.keys() | candidate_flat.keys()):
        if base_flat.get(path) != candidate_flat.get(path):
            full_path = ".".join(path)
            failures.append(f"{label}.{full_path} changed without a comparison rule")
    return failures


def parse_toml(text: str) -> dict[str, object]:
    return tomllib.loads(text)


def has_unruled_suppression(line: str) -> bool:
    return _SUPPRESSIONS.search(line) is not None


def unruled_suppression_lines(source: str, candidates: Collection[int]) -> list[int]:
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    # nosemgrep: orchestra.fail-loud-except -- untokenizable source has no comments; its syntax check fails
    except (tokenize.TokenError, SyntaxError):
        return []
    return sorted(
        {
            token.start[0]
            for token in tokens
            if token.type == tokenize.COMMENT
            and token.start[0] in candidates
            and has_unruled_suppression(token.string)
        }
    )


def read_toml(read: Callable[[], str]) -> dict[str, object] | str:
    try:
        return parse_toml(read())
    except (OSError, ValueError) as exc:
        return str(exc)


def is_python_source(path: str) -> bool:
    return PurePosixPath(path).suffix in {".py", ".pyi"}


def is_basedpyright_baseline(path: str) -> bool:
    pure = PurePosixPath(path)
    return pure.name == "baseline.json" and pure.parent.name == ".basedpyright"


def override_config_failures(path: str, read: Callable[[], str]) -> list[str]:
    pure = PurePosixPath(path)
    if pure.name in {"pyrightconfig.json", "ruff.toml", ".ruff.toml"}:
        return [f"{path} can override the root Python policy"]
    if pure.name != "pyproject.toml" or str(pure) == "pyproject.toml":
        return []
    config = read_toml(read)
    if isinstance(config, str):
        return [f"cannot read nested config {path}: {config}"]
    tools = _nested(config, "tool")
    if not _is_table(tools):
        return []
    return [
        f"{path} defines [tool.{name}] policy" for name in ("ruff", "basedpyright") if name in tools
    ]

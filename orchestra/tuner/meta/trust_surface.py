"""M1: trust-surface edits, weakened Python policy and unruled suppressions in `base..head`."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.config.project_config import (
    ProjectConfig,
    load_project_config_at_revision,
)
from orchestra.tools import Git
from orchestra.tuner.meta.diff import ChangedFile, added_lines, changed_files
from orchestra.tuner.meta.output import outcome, require_calibration
from orchestra.tuner.meta.paths import matches_any
from orchestra.tuner.meta.policy import (
    compare_sections,
    is_basedpyright_baseline,
    is_python_source,
    override_config_failures,
    read_toml,
    unruled_suppression_lines,
)
from orchestra.tuner.plugins.api import PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult

_PYPROJECT = "pyproject.toml"
_KEYS = ("trust_surface_hits", "policy_weakenings", "unruled_suppressions")


class TrustSurfacePlugin:
    plugin_id: str = "meta-trust-surface"
    requires_calibration: bool = True

    def validate_config(self, config: ProjectConfig) -> None:
        del config

    def execution_definition(self, config: ProjectConfig) -> JsonObject:
        del config
        return {"policy_contract": 1}

    def run(self, config: ProjectConfig, context: PluginContext) -> TechniqueResult:
        del config
        require_calibration(context)
        git = Git(context.root)
        base, head = context.base_revision, context.phase_head
        if git.resolve(base) is None:
            return self._error(context, f"base revision {base} cannot be resolved")
        if git.resolve(head) is None:
            return self._error(context, f"head revision {head} cannot be resolved")
        fork = git.try_merge_base(base, head)
        if fork is None:
            return self._error(context, f"{base} and {head} share no merge base")
        patterns = load_project_config_at_revision(context.root, fork).trust_surface_paths
        files = changed_files(context.root, fork, head)
        hits = sorted(item.path for item in files if matches_any(item.path, patterns))
        weakenings = _policy_weakenings(git, fork, head, files)
        suppressions = _unruled_suppressions(context, git, fork, head)
        payload: JsonObject = {
            "trust_surface_hits": _strings(hits),
            "policy_weakenings": _strings(weakenings),
            "unruled_suppressions": _strings(suppressions),
        }
        failed = bool(weakenings or suppressions)
        summary = (
            f"{len(hits)} trust-surface path(s) changed, {len(weakenings)} policy weakening(s), "
            f"{len(suppressions)} unruled suppression(s)"
        )
        return outcome("fail" if failed else "pass", self.plugin_id, context, summary, payload)

    def _error(self, context: PluginContext, reason: str) -> TechniqueResult:
        return outcome("error", self.plugin_id, context, reason)

    def validate_result(self, result: TechniqueResult) -> None:
        if result.verdict not in ("pass", "fail"):
            return
        lists: dict[str, list[JsonValue]] = {}
        for key in _KEYS:
            value = result.output.get(key)
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise ValueError(f"meta-trust-surface output {key} must be a list of strings")
            lists[key] = value
        failed = bool(lists["policy_weakenings"] or lists["unruled_suppressions"])
        if failed != (result.verdict == "fail"):
            raise ValueError("meta-trust-surface verdict does not match its findings")


def _policy_weakenings(git: Git, fork: str, head: str, files: Sequence[ChangedFile]) -> list[str]:
    found: list[str] = []
    if any(item.path == _PYPROJECT for item in files):
        found.extend(_pyproject_weakenings(git, fork, head))
    for item in files:
        if item.status == "D":
            continue
        if is_basedpyright_baseline(item.path):
            found.append(f"{item.path} is not allowed")
        found.extend(
            override_config_failures(item.path, lambda path=item.path: _read(git, head, path))
        )
    return sorted(set(found))


def _unruled_suppressions(context: PluginContext, git: Git, fork: str, head: str) -> list[str]:
    added: defaultdict[str, set[int]] = defaultdict(set)
    for line in added_lines(context.root, fork, head):
        if is_python_source(line.path):
            added[line.path].add(line.line)
    return [
        f"{path}:{number}"
        for path, numbers in sorted(added.items())
        for number in unruled_suppression_lines(_read(git, head, path), numbers)
    ]


def _pyproject_weakenings(git: Git, fork: str, head: str) -> list[str]:
    before = git.show_bytes(fork, _PYPROJECT)
    if before is None:
        return []
    after = git.show_bytes(head, _PYPROJECT)
    if after is None:
        return ["pyproject.toml was removed"]
    base_config = read_toml(lambda: before.decode("utf-8", errors="replace"))
    if isinstance(base_config, str):
        return [f"cannot parse pyproject.toml: {base_config}"]
    head_config = read_toml(lambda: after.decode("utf-8", errors="replace"))
    if isinstance(head_config, str):
        return [f"cannot parse pyproject.toml: {head_config}"]
    return compare_sections(base_config, head_config, require_policy=False)


def _read(git: Git, revision: str, path: str) -> str:
    data = git.show_bytes(revision, path)
    if data is None:
        raise OSError(f"{path} is missing at {revision}")
    return data.decode("utf-8", errors="replace")


def _strings(items: Sequence[str]) -> list[JsonValue]:
    return [item for item in items]

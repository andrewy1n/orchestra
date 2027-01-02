"""Project policy and runner configuration from orchestra.toml."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal, TypeGuard
from urllib.parse import urlsplit

from orchestra.canon.config import SettingField
from orchestra.canon.extensions import PluginCatalogError, resolve_plugin
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.tools.errors import OrchestraError, ToolError, ToolNotFoundError
from orchestra.tools.git import Git
from orchestra.tools.path_pattern import DEFAULT_TEST_PATHS, invalid_pattern

CONFIG_PATH = "orchestra.toml"
BEFORE_IMAGES = ".suite/capture-base"
AFTER_IMAGES = ".suite/capture-head"
DEFAULT_SMALL_WAVE_BUDGET_MINUTES = 15
DEFAULT_LONE_TASK_INLINE_MINUTES = 10
DEFAULT_JOB_TIMEOUT_SECONDS = 900
DEFAULT_TOUR_TIMEOUT_SECONDS = 900
DEFAULT_DEV_IDLE_TIMEOUT = 1800
DEFAULT_DEV_SEED = "default"
DEFAULT_DEV_READINESS_TIMEOUT = 10
DEV_READINESS_KINDS = ("tcp", "http", "command")
DEFAULT_AGENT_ADAPTER = "claude-cli"
DEFAULT_FIX_RETRIES = 2
DEFAULT_POLL_INTERVAL_SECONDS = 10
DEFAULT_QUEUE_PARALLEL = 1
MAX_PARALLEL = 4
StageName = Literal["task", "phase", "milestone"]
PluginName = str
TRIGGERS: tuple[str, ...] = (
    "edit",
    "commit",
    "task-close",
    "phase-verify",
    "land",
    "post-merge",
    "schedule",
)
CI_WORKFLOW_TRIGGERS: tuple[str, ...] = ("post-merge", "schedule")
AREA_TRIGGERS: tuple[str, ...] = ("post-merge", "schedule")
CHECK_KINDS = ("static", "dynamic", "review", "human")
CHECK_GATES = ("block", "advise")
Dimension = Literal[
    "behavior",
    "boundary",
    "invariant",
    "regression",
    "architecture",
    "integration",
    "operational",
    "meta",
]
Fidelity = Literal["static", "unit", "boundary", "system", "installed", "judgment"]
Disposition = Literal["block", "surface", "advise"]
DIMENSIONS: tuple[Dimension, ...] = (
    "behavior",
    "boundary",
    "invariant",
    "regression",
    "architecture",
    "integration",
    "operational",
    "meta",
)
FIDELITIES: tuple[Fidelity, ...] = (
    "static",
    "unit",
    "boundary",
    "system",
    "installed",
    "judgment",
)
DISPOSITIONS: tuple[Disposition, ...] = ("block", "surface", "advise")
_DEFAULT_CHECK_SEMANTICS: Mapping[str, tuple[Dimension, Fidelity]] = {
    "static": ("architecture", "static"),
    "dynamic": ("regression", "unit"),
    "review": ("behavior", "judgment"),
    "human": ("behavior", "judgment"),
}
DEFAULT_DOMAIN_PROFILES: Mapping[str, tuple[Dimension, ...]] = {
    "general": ("behavior", "regression", "architecture"),
    "api-data": ("behavior", "boundary", "regression", "architecture"),
    "guard-security": ("behavior", "boundary", "invariant", "architecture", "meta"),
    "refactor": ("regression", "architecture", "integration"),
    "ui": ("behavior", "integration", "architecture"),
}
DEFAULT_CHECK_TIMEOUT_SECONDS = 1800
DEFAULT_OK_EXIT_CODES: tuple[int, ...] = (0, 1)
DEFAULT_GATE = "block"
DEFAULT_TRUST_SURFACE_PATHS: tuple[str, ...] = ("orchestra.toml",)
DEFAULT_RUNNER = (
    "python3",
    "-m",
    "pytest",
    "-o",
    "junit_family=xunit1",
    "{tests}",
    "--junitxml={report}",
)


class ProjectConfigError(OrchestraError, ValueError):
    """The project config is missing, malformed, or invalid."""


@dataclass(frozen=True)
class ExecutorSettings:
    small_wave_budget_minutes: int = DEFAULT_SMALL_WAVE_BUDGET_MINUTES
    lone_task_inline_minutes: int = DEFAULT_LONE_TASK_INLINE_MINUTES


DEFAULT_EXECUTOR_SETTINGS = ExecutorSettings()


DevReadinessKind = Literal["tcp", "http", "command"]
SandboxMode = Literal["required", "off"]
SANDBOX_MODES: tuple[SandboxMode, ...] = ("required", "off")
DEFAULT_SANDBOX_MODE: SandboxMode = "required"
_PROJECT_SOURCE = (CONFIG_PATH,)
_MACHINE_SOURCE = (CONFIG_PATH, "~/.canon/config.toml", "orchestra.local.toml")
DELIVER_FIELDS: tuple[SettingField, ...] = (
    SettingField(
        "adapter",
        "str",
        DEFAULT_AGENT_ADAPTER,
        None,
        _PROJECT_SOURCE,
        "Agent CLI plugin used when no [agents] table exists.",
    ),
    SettingField(
        "model",
        "str",
        None,
        None,
        _PROJECT_SOURCE,
        "Model passed to the single-runner adapter.",
    ),
    SettingField(
        "job_timeout_s",
        "int",
        DEFAULT_JOB_TIMEOUT_SECONDS,
        None,
        _MACHINE_SOURCE,
        "Seconds allowed for one agent job and for the finish wait.",
    ),
    SettingField(
        "fix_retries",
        "int",
        DEFAULT_FIX_RETRIES,
        None,
        _MACHINE_SOURCE,
        "Fix rounds after a failed check or review.",
    ),
    SettingField(
        "poll_interval_s",
        "int",
        DEFAULT_POLL_INTERVAL_SECONDS,
        None,
        _MACHINE_SOURCE,
        "Seconds between merge, sync and verification polls.",
    ),
    SettingField(
        "sandbox",
        "str",
        DEFAULT_SANDBOX_MODE,
        None,
        _PROJECT_SOURCE,
        "OS sandbox mode for agent jobs.",
    ),
    SettingField(
        "sandbox_writable_paths",
        "list",
        (),
        None,
        _PROJECT_SOURCE,
        "Extra writable directories for sandboxed jobs.",
    ),
    SettingField(
        "worktree_setup",
        "str",
        None,
        None,
        _PROJECT_SOURCE,
        "Command that prepares a new phase worktree.",
    ),
    SettingField(
        "builder_checks",
        "list",
        (),
        None,
        _PROJECT_SOURCE,
        "Command checks that a build job runs before it finishes.",
    ),
)
LAND_FIELDS: tuple[SettingField, ...] = (
    SettingField("adapter", "str", "none", None, _PROJECT_SOURCE, "Landing adapter plugin."),
    SettingField(
        "merge",
        "str",
        "human",
        None,
        _PROJECT_SOURCE,
        "Merge policy for a pull request into main.",
    ),
    SettingField(
        "ui",
        "str",
        "human",
        None,
        _PROJECT_SOURCE,
        "Merge policy for a UI change.",
    ),
    SettingField(
        "milestone",
        "str",
        "human",
        None,
        _PROJECT_SOURCE,
        "Merge policy for a pull request into a milestone branch.",
    ),
    SettingField(
        "config",
        "table",
        None,
        None,
        _PROJECT_SOURCE,
        "Adapter-specific landing configuration.",
    ),
    SettingField(
        "merge_timeout_s",
        "int",
        None,
        "deliver.job_timeout_s",
        _MACHINE_SOURCE,
        "Seconds allowed for merge, sync and post-merge waits.",
    ),
)
QUEUE_FIELDS: tuple[SettingField, ...] = (
    SettingField(
        "shutdown_timeout_s",
        "int",
        None,
        "deliver.job_timeout_s",
        _MACHINE_SOURCE,
        "Seconds the queue waits for running items after a stop.",
    ),
    SettingField(
        "parallel",
        "int",
        DEFAULT_QUEUE_PARALLEL,
        None,
        _MACHINE_SOURCE,
        "Active phases that may run at the same time.",
    ),
)


@dataclass(frozen=True)
class DevReadiness:
    kind: DevReadinessKind
    timeout: int = DEFAULT_DEV_READINESS_TIMEOUT
    path: str = "/"
    argv: tuple[str, ...] = ()


@dataclass(frozen=True)
class DevService:
    name: str
    argv: tuple[str, ...]
    cwd: str
    depends_on: tuple[str, ...]
    readiness: DevReadiness
    prepare: tuple[str, ...] = ()


@dataclass(frozen=True)
class DevConfig:
    idle_timeout: int = DEFAULT_DEV_IDLE_TIMEOUT
    seed: str = DEFAULT_DEV_SEED
    preview: str | None = None
    services: Mapping[str, DevService] = field(default_factory=lambda: {})


@dataclass(frozen=True)
class DeliverSettings:
    adapter: str = DEFAULT_AGENT_ADAPTER
    model: str | None = None
    job_timeout_s: int = DEFAULT_JOB_TIMEOUT_SECONDS
    fix_retries: int = DEFAULT_FIX_RETRIES
    poll_interval_s: int = DEFAULT_POLL_INTERVAL_SECONDS
    sandbox: SandboxMode = DEFAULT_SANDBOX_MODE
    sandbox_writable_paths: tuple[str, ...] = ()
    worktree_setup: str | None = None
    builder_checks: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReviewExternalSettings:
    reviewers: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReviewVisualSettings:
    check: str
    output_dir: str
    dashboard_url: str
    runner_tag: str | None = None


@dataclass(frozen=True)
class ReviewTourSettings:
    command: str
    guide: str
    cwd: str | None = None
    timeout: int = DEFAULT_TOUR_TIMEOUT_SECONDS


TourSettings = ReviewTourSettings
DEFAULT_TOUR_TIMEOUT = DEFAULT_TOUR_TIMEOUT_SECONDS


@dataclass(frozen=True)
class ReviewSettings:
    external: ReviewExternalSettings = field(default_factory=ReviewExternalSettings)
    owned_rules: str | None = None
    rules: str | None = None
    visual: ReviewVisualSettings | None = None
    tour: ReviewTourSettings | None = None


@dataclass(frozen=True)
class CheckSpec:
    id: str
    kind: str
    command: str | None = None
    plugin: str | None = None
    cwd: str | None = None
    timeout: int = DEFAULT_CHECK_TIMEOUT_SECONDS
    gate: str | None = None
    scope: tuple[str, ...] = ()
    deterministic: bool = False
    retries: int = 0
    sarif: bool = False
    ok_exit_codes: tuple[int, ...] = DEFAULT_OK_EXIT_CODES
    dimension: Dimension = "architecture"
    fidelity: Fidelity = "static"
    disposition: Disposition | None = None
    surfaces: tuple[str, ...] = ()
    cache: bool = False
    inputs: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    refresh: str | None = None


@dataclass(frozen=True)
class LevelSpec:
    name: str
    trigger: str
    budget: int
    checks: tuple[str, ...]
    gate: str | None = None
    area: str | None = None


@dataclass(frozen=True)
class CiOnly:
    run: str
    reason: str


@dataclass(frozen=True)
class CiSpec:
    workflow: str = ""
    python: str = ""
    checks: tuple[str, ...] = ()
    only: tuple[CiOnly, ...] = ()
    workflows: Mapping[str, str] = field(default_factory=lambda: {})


@dataclass(frozen=True)
class TrustSurfaceSpec:
    paths: tuple[str, ...] = DEFAULT_TRUST_SURFACE_PATHS


@dataclass(frozen=True)
class VerificationConfig:
    trust_surface: TrustSurfaceSpec = field(default_factory=TrustSurfaceSpec)
    domains: Mapping[str, tuple[Dimension, ...]] = field(
        default_factory=lambda: dict(DEFAULT_DOMAIN_PROFILES)
    )
    test_paths: tuple[str, ...] = DEFAULT_TEST_PATHS
    full_suite: Literal["ci", "local"] | None = None
    suites: tuple[str, ...] = ()


def effective_disposition(check: CheckSpec, level: LevelSpec | None = None) -> Disposition:
    if check.disposition is not None:
        return check.disposition
    if check.gate is not None:
        return "block" if check.gate == "block" else "advise"
    if level is not None and level.gate is not None:
        return "block" if level.gate == "block" else "advise"
    return "block"


def effective_gate(check: CheckSpec, level: LevelSpec) -> str:
    return "block" if effective_disposition(check, level) == "block" else "advise"


@dataclass(frozen=True)
class ProjectConfig:
    runner: tuple[str, ...]
    land_adapter: str
    land_configured: bool
    merge_policy: Literal["human", "auto"]
    verify_config: Mapping[str, JsonObject]
    land_config: JsonObject
    replay_technique: str
    small_wave_budget_minutes: int
    merge_evidence_adapter: str | None = None
    merge_evidence_config: JsonObject = field(default_factory=dict)
    lone_task_inline_minutes: int = DEFAULT_LONE_TASK_INLINE_MINUTES
    checks: Mapping[str, CheckSpec] = field(default_factory=lambda: {})
    levels: Mapping[str, LevelSpec] = field(default_factory=lambda: {})
    ci: CiSpec = field(default_factory=CiSpec)
    verification: VerificationConfig = field(default_factory=VerificationConfig)
    deliver: DeliverSettings = field(default_factory=DeliverSettings)
    review: ReviewSettings = field(default_factory=ReviewSettings)
    ui_policy: Literal["human", "auto"] = "human"
    milestone_policy: Literal["human", "auto"] = "human"
    dev: DevConfig | None = None
    base_capture_setup: str | None = None
    merge_timeout_s: int = DEFAULT_JOB_TIMEOUT_SECONDS
    shutdown_timeout_s: int = DEFAULT_JOB_TIMEOUT_SECONDS
    queue_parallel: int = DEFAULT_QUEUE_PARALLEL

    @property
    def executor_settings(self) -> ExecutorSettings:
        return ExecutorSettings(self.small_wave_budget_minutes, self.lone_task_inline_minutes)

    @property
    def trust_surface_paths(self) -> tuple[str, ...]:
        return self.verification.trust_surface.paths

    def expected_dimensions(self, domain: str) -> tuple[Dimension, ...]:
        if domain not in self.verification.domains:
            raise ProjectConfigError(f"unknown verification domain: {domain!r}")
        return self.verification.domains[domain]


def load_project_config(root: Path | str) -> ProjectConfig:
    """Load the required project config from the working tree."""
    path = Path(root) / CONFIG_PATH
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ProjectConfigError(f"required project config is missing: {path}") from exc
    except UnicodeDecodeError as exc:
        raise ProjectConfigError(f"cannot decode project config: {path}") from exc
    except OSError as exc:
        raise ProjectConfigError(f"cannot read project config: {path}") from exc
    return parse_project_config(text, source=str(path))


def load_project_config_at_revision(root: Path | str, revision: str) -> ProjectConfig:
    """Load orchestra.toml from a committed revision, ignoring worktree edits."""
    try:
        git = Git(Path(root))
        commit = git.resolve(revision)
        if commit is None:
            raise ProjectConfigError(f"cannot resolve commit {revision}")
        blob = git.show_bytes(commit, CONFIG_PATH)
        if blob is None:
            raise ProjectConfigError(f"cannot load {CONFIG_PATH} at commit {revision}")
        text = blob.decode("utf-8")
    except ToolNotFoundError as exc:
        raise ProjectConfigError("git executable not found while loading project config") from exc
    except ToolError as exc:
        raise ProjectConfigError(exc.stderr.strip() or str(exc)) from exc
    except UnicodeDecodeError as exc:
        raise ProjectConfigError(f"cannot decode {CONFIG_PATH} at {revision}: {exc}") from exc
    return parse_project_config(text, source=f"{CONFIG_PATH} at {commit}")


def parse_project_config(text: str, *, source: str) -> ProjectConfig:
    try:
        raw = load_toml(text)
    except ValueError as exc:
        raise ProjectConfigError(f"invalid TOML in {source}: {exc}") from exc
    root = toml_table(raw, source)
    verify = toml_table(root.get("verify"), "verify")
    _reject_old_sections(root, verify)
    unit_value = verify.get("unit")
    unit = toml_table(unit_value, "verify.unit")
    runner_value = unit.get("runner")
    if runner_value is None:
        raise ProjectConfigError("verify.unit.runner is required")
    runner = string_list(runner_value, "verify.unit.runner")
    if not runner:
        raise ProjectConfigError("verify.unit.runner must be a non-empty argv list")
    if runner.count("{tests}") != 1 or not any("{report}" in arg for arg in runner):
        raise ProjectConfigError("verify.unit.runner must include {tests} once and {report}")
    land_value = root.get("land")
    execute = toml_table(root.get("execute", {}), "execute")
    small_wave_budget_minutes = _parse_small_wave_budget(execute)
    lone_task_inline_minutes = _parse_lone_task_inline(execute)
    evidence_adapter, evidence_config = _parse_merge_evidence(root.get("merge_evidence"))
    checks = _parse_checks(root.get("checks"))
    levels = _parse_levels(root.get("levels"), checks)
    review = _parse_review(root.get("review"))
    if review.visual is not None:
        capture = checks.get(review.visual.check)
        if capture is None or capture.command is None:
            raise ProjectConfigError(
                f"review.visual.check must name a command check: {review.visual.check}"
            )
    deliver = _parse_deliver(root.get("deliver"), checks)
    ci = _parse_ci(root.get("ci"), checks)
    verify_config = _parse_verify_config(verify)
    verification = _parse_full_suite(
        _parse_verification(root.get("verification")),
        verify_config,
        checks,
        levels,
        ci,
        evidence_adapter,
    )
    return ProjectConfig(
        runner=runner,
        land_adapter=_parse_land_adapter(land_value),
        land_configured=land_value is not None,
        merge_policy=_parse_land_policy(land_value, "merge"),
        ui_policy=_parse_land_policy(land_value, "ui"),
        milestone_policy=_parse_land_policy(land_value, "milestone"),
        verify_config=verify_config,
        land_config=_parse_land_config(land_value),
        replay_technique=_parse_replay_technique(verify.get("replay")),
        small_wave_budget_minutes=small_wave_budget_minutes,
        merge_evidence_adapter=evidence_adapter,
        merge_evidence_config=evidence_config,
        lone_task_inline_minutes=lone_task_inline_minutes,
        checks=checks,
        levels=levels,
        ci=ci,
        verification=verification,
        deliver=deliver,
        review=review,
        dev=_parse_dev(root.get("dev")),
        base_capture_setup=_parse_base_capture(root.get("base_capture")),
        merge_timeout_s=_parse_merge_timeout(land_value, deliver.job_timeout_s),
        shutdown_timeout_s=_parse_queue_timeout(root.get("queue"), deliver.job_timeout_s),
        queue_parallel=_parse_queue_parallel(root.get("queue")),
    )


def _parse_base_capture(value: object) -> str | None:
    if value is None:
        return None
    raw = toml_table(value, "base_capture")
    for key in raw.keys() - {"setup"}:
        raise ProjectConfigError(f"base_capture has an unknown key: {key}; use setup")
    setup = optional_string(raw, "setup", "base_capture")
    if setup is None:
        raise ProjectConfigError("base_capture.setup is required")
    return setup


def _parse_command_checks(
    value: object, label: str, checks: Mapping[str, CheckSpec]
) -> tuple[str, ...]:
    listed = string_list(value, label)
    for check_id in listed:
        if check_id not in checks:
            raise ProjectConfigError(f"{label} lists an unknown check: {check_id}")
        if checks[check_id].command is None:
            raise ProjectConfigError(f"{label} lists a check with no command: {check_id}")
    return listed


def _parse_builder_checks(value: object, checks: Mapping[str, CheckSpec]) -> tuple[str, ...]:
    listed = _parse_command_checks(value, "deliver.builder_checks", checks)
    for check_id in listed:
        if re.search(r"\{\w+\}", checks[check_id].command or ""):
            raise ProjectConfigError(
                f"deliver.builder_checks lists a check with a placeholder command: {check_id}"
            )
    return listed


def _parse_deliver(value: object, checks: Mapping[str, CheckSpec]) -> DeliverSettings:
    if value is None:
        return DeliverSettings()
    raw = toml_table(value, "deliver")
    keys = tuple(field.name for field in DELIVER_FIELDS)
    for key in raw:
        if key not in keys:
            raise ProjectConfigError(f"deliver has an unknown key: {key}; use {', '.join(keys)}")
    retries = raw.get("fix_retries", DEFAULT_FIX_RETRIES)
    if type(retries) is not int or retries < 0:
        raise ProjectConfigError("deliver.fix_retries must be a non-negative integer")
    writable = string_list(raw.get("sandbox_writable_paths", []), "deliver.sandbox_writable_paths")
    if not all(item.strip() for item in writable):
        raise ProjectConfigError("deliver.sandbox_writable_paths must not contain empty strings")
    for item in writable:
        if not Path(item).expanduser().is_absolute():
            raise ProjectConfigError(
                f"deliver.sandbox_writable_paths entries must be absolute (or start with ~): {item!r}"
            )
    return DeliverSettings(
        adapter=_parse_agent_adapter(raw),
        model=optional_string(raw, "model", "deliver"),
        job_timeout_s=positive_int(
            raw.get("job_timeout_s", DEFAULT_JOB_TIMEOUT_SECONDS), "deliver.job_timeout_s"
        ),
        fix_retries=retries,
        poll_interval_s=positive_int(
            raw.get("poll_interval_s", DEFAULT_POLL_INTERVAL_SECONDS), "deliver.poll_interval_s"
        ),
        sandbox=_parse_sandbox_mode(raw.get("sandbox")),
        sandbox_writable_paths=writable,
        worktree_setup=optional_string(raw, "worktree_setup", "deliver"),
        builder_checks=_parse_builder_checks(raw.get("builder_checks", []), checks),
    )


def _parse_dev(value: object) -> DevConfig | None:
    if value is None:
        return None
    raw = toml_table(value, "dev")
    allowed = {"idle_timeout", "seed", "preview", "services"}
    for key in raw:
        if key not in allowed:
            raise ProjectConfigError(
                f"dev has an unknown key: {key}; use idle_timeout, seed, preview or services"
            )
    idle_timeout = positive_int(
        raw.get("idle_timeout", DEFAULT_DEV_IDLE_TIMEOUT), "dev.idle_timeout"
    )
    seed = raw.get("seed", DEFAULT_DEV_SEED)
    if not isinstance(seed, str) or not seed.strip():
        raise ProjectConfigError("dev.seed must be a non-empty string")
    preview = optional_string(raw, "preview", "dev")
    services_value = raw.get("services")
    if services_value is None:
        raise ProjectConfigError("dev.services is required")
    services_table = toml_table(services_value, "dev.services")
    if not services_table:
        raise ProjectConfigError("dev.services must declare at least one service")
    services = {name: _parse_dev_service(name, item) for name, item in services_table.items()}
    _validate_dev_graph(services, preview)
    return DevConfig(
        idle_timeout=idle_timeout,
        seed=seed,
        preview=preview,
        services=services,
    )


def _parse_dev_service(name: str, value: object) -> DevService:
    if not name.strip() or "/" in name or name in {".", ".."}:
        raise ProjectConfigError(f"dev.services name is invalid: {name!r}")
    label = f"dev.services.{name}"
    raw = toml_table(value, label)
    allowed = {"argv", "cwd", "depends_on", "readiness", "prepare"}
    for key in raw:
        if key not in allowed:
            raise ProjectConfigError(
                f"{label} has an unknown key: {key}; use argv, cwd, depends_on, readiness or prepare"
            )
    argv = string_list(raw.get("argv"), f"{label}.argv")
    if not argv or not all(item.strip() for item in argv):
        raise ProjectConfigError(f"{label}.argv must be a non-empty argv list")
    cwd = raw.get("cwd", ".")
    if not isinstance(cwd, str) or not cwd.strip():
        raise ProjectConfigError(f"{label}.cwd must be a non-empty relative path")
    _validate_relative_path(cwd, f"{label}.cwd")
    depends_on = string_list(raw.get("depends_on", []), f"{label}.depends_on")
    prepare = string_list(raw.get("prepare", []), f"{label}.prepare")
    if prepare and not all(item.strip() for item in prepare):
        raise ProjectConfigError(f"{label}.prepare must not contain empty strings")
    return DevService(
        name=name,
        argv=argv,
        cwd=cwd,
        depends_on=depends_on,
        readiness=_parse_dev_readiness(raw.get("readiness"), label),
        prepare=prepare,
    )


def _parse_dev_readiness(value: object, label: str) -> DevReadiness:
    if value is None:
        raise ProjectConfigError(f"{label}.readiness is required")
    if isinstance(value, str):
        if value not in DEV_READINESS_KINDS:
            raise ProjectConfigError(f"{label}.readiness must be tcp, http or command")
        if value == "command":
            raise ProjectConfigError(f"{label}.readiness command requires argv")
        string_kind: DevReadinessKind = "tcp" if value == "tcp" else "http"
        return DevReadiness(string_kind)
    raw = toml_table(value, f"{label}.readiness")
    allowed = {"kind", "timeout", "path", "argv"}
    for key in raw:
        if key not in allowed:
            raise ProjectConfigError(
                f"{label}.readiness has an unknown key: {key}; use kind, timeout, path or argv"
            )
    kind_value = raw.get("kind")
    if kind_value == "tcp":
        kind: DevReadinessKind = "tcp"
    elif kind_value == "http":
        kind = "http"
    elif kind_value == "command":
        kind = "command"
    else:
        raise ProjectConfigError(f"{label}.readiness.kind must be tcp, http or command")
    timeout = positive_int(
        raw.get("timeout", DEFAULT_DEV_READINESS_TIMEOUT), f"{label}.readiness.timeout"
    )
    path = raw.get("path", "/")
    if not isinstance(path, str) or not path.startswith("/"):
        raise ProjectConfigError(f"{label}.readiness.path must be an absolute URL path")
    argv = string_list(raw.get("argv", []), f"{label}.readiness.argv")
    if kind == "command" and (not argv or not all(item.strip() for item in argv)):
        raise ProjectConfigError(f"{label}.readiness.argv is required for command readiness")
    if kind != "command" and argv:
        raise ProjectConfigError(f"{label}.readiness.argv is only valid for command readiness")
    return DevReadiness(kind, timeout, path, argv)


def _validate_relative_path(value: str, label: str) -> None:
    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        raise ProjectConfigError(f"{label} must be a relative path inside the worktree")


def _validate_dev_graph(services: Mapping[str, DevService], preview: str | None) -> None:
    if preview is not None and preview not in services:
        raise ProjectConfigError(f"dev.preview names an unknown service: {preview}")
    for service in services.values():
        for dependency in service.depends_on:
            if dependency not in services:
                raise ProjectConfigError(
                    f"dev.services.{service.name}.depends_on names an unknown service: {dependency}"
                )
            if dependency == service.name:
                raise ProjectConfigError(f"dev.services.{service.name} cannot depend on itself")
    visiting: set[str] = set()
    visited: set[str] = set()

    def walk(name: str) -> None:
        if name in visited:
            return
        if name in visiting:
            raise ProjectConfigError(f"dev.services has a dependency cycle at {name}")
        visiting.add(name)
        for dependency in services[name].depends_on:
            walk(dependency)
        visiting.remove(name)
        visited.add(name)

    for name in services:
        walk(name)


def _parse_review(value: object) -> ReviewSettings:
    if value is None:
        return ReviewSettings()
    raw = toml_table(value, "review")
    for key in raw:
        if key not in {"external", "owned_rules", "rules", "visual", "tour"}:
            raise ProjectConfigError(
                "review has an unknown key: "
                f"{key}; use external, owned_rules, rules, visual or tour"
            )
    owned_rules = raw.get("owned_rules")
    if owned_rules is not None and (not isinstance(owned_rules, str) or not owned_rules.strip()):
        raise ProjectConfigError("review.owned_rules must be a non-empty path")
    visual = _parse_review_visual(raw["visual"]) if "visual" in raw else None
    tour = _parse_review_tour(raw["tour"], visual is not None) if "tour" in raw else None
    return ReviewSettings(
        external=_parse_review_external(raw.get("external")),
        owned_rules=owned_rules,
        rules=optional_string(raw, "rules", "review"),
        visual=visual,
        tour=tour,
    )


def _parse_review_visual(value: object) -> ReviewVisualSettings:
    label = "review.visual"
    raw = toml_table(value, label)
    for key in raw.keys() - {"check", "output_dir", "runner_tag", "dashboard_url"}:
        raise ProjectConfigError(f"{label} has an unknown key: {key}")
    check = optional_string(raw, "check", label)
    if check is None:
        raise ProjectConfigError(f"{label}.check is required")
    output_dir = optional_string(raw, "output_dir", label)
    if output_dir is None:
        raise ProjectConfigError(f"{label}.output_dir is required")
    path = Path(output_dir)
    if path.is_absolute() or not path.parts or ".." in path.parts:
        raise ProjectConfigError(
            f"{label}.output_dir must be a relative directory inside the worktree"
        )
    for reserved in (BEFORE_IMAGES, AFTER_IMAGES):
        if path.is_relative_to(reserved) or Path(reserved).is_relative_to(path):
            raise ProjectConfigError(f"{label}.output_dir must not overlap {reserved}")
    dashboard_url = optional_string(raw, "dashboard_url", label)
    if dashboard_url is None:
        raise ProjectConfigError(f"{label}.dashboard_url is required")
    message = f"{label}.dashboard_url must be an HTTP or HTTPS URL with no query or fragment"
    try:
        url = urlsplit(dashboard_url)
        _ = url.port
    except ValueError as error:
        raise ProjectConfigError(message) from error
    spaced = any(char.isspace() for char in dashboard_url)
    suffixed = "?" in dashboard_url or "#" in dashboard_url
    if url.scheme not in {"http", "https"} or not url.hostname or spaced or suffixed:
        raise ProjectConfigError(message)
    return ReviewVisualSettings(
        check=check,
        output_dir=output_dir,
        runner_tag=optional_string(raw, "runner_tag", label),
        dashboard_url=dashboard_url,
    )


def _parse_review_tour(value: object, has_visual: bool) -> ReviewTourSettings:
    label = "review.tour"
    if not has_visual:
        raise ProjectConfigError("review.tour requires review.visual")
    raw = toml_table(value, label)
    for key in raw.keys() - {"command", "guide", "cwd", "timeout"}:
        raise ProjectConfigError(f"{label} has an unknown key: {key}")
    command = optional_string(raw, "command", label)
    if command is None:
        raise ProjectConfigError(f"{label}.command is required")
    guide = optional_string(raw, "guide", label)
    if guide is None:
        raise ProjectConfigError(f"{label}.guide is required")
    _validate_relative_path(guide, f"{label}.guide")
    cwd = optional_string(raw, "cwd", label)
    if cwd is not None:
        _validate_relative_path(cwd, f"{label}.cwd")
    timeout = positive_int(raw.get("timeout", DEFAULT_TOUR_TIMEOUT_SECONDS), f"{label}.timeout")
    return ReviewTourSettings(command=command, guide=guide, cwd=cwd, timeout=timeout)


def load_review_rules(work: Path, configured_path: str | None) -> dict[str, str]:
    if configured_path is None:
        return {}
    path = (work / configured_path).resolve()
    if not path.is_relative_to(work.resolve()):
        raise ProjectConfigError(f"review.rules must name a file in the phase worktree: {path}")
    try:
        data = toml_table(load_toml(path.read_text(encoding="utf-8")), str(path))
    except (OSError, ValueError) as exc:
        raise ProjectConfigError(f"cannot load review rules from {path}: {exc}") from exc
    entries = data.get("rule")
    if not _is_object_list(entries) or not entries:
        raise ProjectConfigError(f"{path}: expected non-empty [[rule]] entries")
    rules: dict[str, str] = {}
    for index, entry in enumerate(entries, start=1):
        label = f"{path}: rule {index}"
        row = toml_table(entry, label)
        name = _review_rule_line(row, "name", label)
        description = _review_rule_line(row, "description", label)
        if name in rules:
            raise ProjectConfigError(f"{path}: duplicate rule {name!r}")
        rules[name] = description
    return rules


def _review_rule_line(row: Mapping[str, object], key: str, label: str) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value.strip() or value.splitlines() != [value]:
        raise ProjectConfigError(f"{label} needs a one-line {key}")
    return value.strip()


def _parse_review_external(value: object) -> ReviewExternalSettings:
    if value is None:
        return ReviewExternalSettings()
    raw = toml_table(value, "review.external")
    for key in raw:
        if key != "reviewers":
            raise ProjectConfigError(f"review.external has an unknown key: {key}; use reviewers")
    if "reviewers" not in raw:
        return ReviewExternalSettings()
    return ReviewExternalSettings(reviewers=_login_list(raw["reviewers"]))


def _login_list(value: object) -> tuple[str, ...]:
    label = "review.external.reviewers"
    if not _is_string_list(value):
        raise ProjectConfigError(f"{label} must be a list of non-empty logins")
    logins = tuple(value)
    if any(not _is_login(login) for login in logins):
        raise ProjectConfigError(f"{label} must be a list of non-empty logins")
    return logins


def _is_login(value: str) -> bool:
    return bool(value) and not any(character.isspace() for character in value)


def _parse_sandbox_mode(value: object) -> SandboxMode:
    if value is None:
        return DEFAULT_SANDBOX_MODE
    for candidate in SANDBOX_MODES:
        if value == candidate:
            return candidate
    raise ProjectConfigError(
        f"deliver.sandbox must be one of {', '.join(SANDBOX_MODES)}, got {value!r}"
    )


def _parse_agent_adapter(raw: Mapping[str, object]) -> str:
    name = optional_string(raw, "adapter", "deliver")
    if name is None:
        return DEFAULT_AGENT_ADAPTER
    try:
        resolve_plugin("conductor.agent", name, key="deliver.adapter")
    except PluginCatalogError as exc:
        raise ProjectConfigError(str(exc)) from exc
    return name


def _reject_old_sections(root: Mapping[str, object], verify: Mapping[str, object]) -> None:
    old: list[str] = []
    if "stages" in verify:
        old.append("verify.stages")
    if "suite" in root:
        old.append("suite")
    land = root.get("land")
    if is_string_mapping(land) and "checks" in land:
        old.append("land.checks")
    if old:
        raise ProjectConfigError(
            f"retired sections present: {', '.join(old)}; declare the work in [checks] "
            "and group it into triggers in [levels]"
        )


def _parse_checks(value: object) -> dict[str, CheckSpec]:
    if value is None:
        return {}
    return {
        check_id: _parse_check(check_id, raw)
        for check_id, raw in toml_table(value, "checks").items()
    }


def _parse_check(check_id: str, value: object) -> CheckSpec:
    label = f"checks.{check_id}"
    raw = toml_table(value, label)
    kind = raw.get("kind")
    if not isinstance(kind, str) or kind not in CHECK_KINDS:
        raise ProjectConfigError(
            f"{label}.kind must be one of {', '.join(CHECK_KINDS)}, got {kind!r}"
        )
    command = optional_string(raw, "command", label)
    plugin = optional_string(raw, "plugin", label)
    if command is not None and plugin is not None:
        raise ProjectConfigError(f"{label} declares both a command and a plugin")
    if command is None and plugin is None:
        raise ProjectConfigError(f"{label} declares neither a command nor a plugin")
    if plugin is not None:
        try:
            resolve_plugin("tuner.verify", plugin)
        except PluginCatalogError as exc:
            raise ProjectConfigError(
                f"{label}.plugin names a plugin that is not installed: {plugin}"
            ) from exc
    gate = raw.get("gate")
    if gate is not None and (not isinstance(gate, str) or gate not in CHECK_GATES):
        raise ProjectConfigError(f"{label}.gate must be block or advise, got {gate!r}")
    inferred_dim, inferred_fid = _DEFAULT_CHECK_SEMANTICS[kind]
    dimension = _parse_dimension(raw.get("dimension"), inferred_dim, f"{label}.dimension")
    fidelity = _parse_fidelity(raw.get("fidelity"), inferred_fid, f"{label}.fidelity")
    disposition = _parse_disposition(raw.get("disposition"), f"{label}.disposition")
    if disposition is not None and gate is not None and disposition != gate:
        raise ProjectConfigError(
            f"{label} declares conflicting disposition ({disposition!r}) and gate ({gate!r})"
        )
    scope = string_list(raw.get("scope", []), f"{label}.scope")
    if not all(scope):
        raise ProjectConfigError(f"{label}.scope must not contain empty strings")
    surfaces = string_list(raw.get("surfaces", []), f"{label}.surfaces")
    if not all(item.strip() for item in surfaces):
        raise ProjectConfigError(f"{label}.surfaces must not contain empty strings")
    deterministic = raw.get("deterministic", False)
    if not isinstance(deterministic, bool):
        raise ProjectConfigError(f"{label}.deterministic must be a boolean")
    retries = raw.get("retries", 0)
    if not isinstance(retries, int) or isinstance(retries, bool) or retries < 0:
        raise ProjectConfigError(f"{label}.retries must be a non-negative integer")
    if retries and deterministic:
        raise ProjectConfigError(f"{label}.retries needs a check that is not deterministic")
    sarif, ok_exit_codes = _parse_sarif_fields(raw, command, plugin, label)
    cache = raw.get("cache", False)
    if not isinstance(cache, bool):
        raise ProjectConfigError(f"{label}.cache must be a boolean")
    if cache and sarif:
        raise ProjectConfigError(f"{label} declares both cache and sarif")
    inputs = string_list(raw.get("inputs", []), f"{label}.inputs")
    if not all(item.strip() for item in inputs):
        raise ProjectConfigError(f"{label}.inputs must not contain empty strings")
    tools = string_list(raw.get("tools", []), f"{label}.tools")
    if not all(item.strip() for item in tools):
        raise ProjectConfigError(f"{label}.tools must not contain empty strings")
    return CheckSpec(
        id=check_id,
        kind=kind,
        command=command,
        plugin=plugin,
        cwd=optional_string(raw, "cwd", label),
        timeout=positive_int(raw.get("timeout", DEFAULT_CHECK_TIMEOUT_SECONDS), f"{label}.timeout"),
        gate=gate,
        scope=scope,
        deterministic=deterministic,
        retries=retries,
        sarif=sarif,
        ok_exit_codes=ok_exit_codes,
        dimension=dimension,
        fidelity=fidelity,
        disposition=disposition,
        surfaces=surfaces,
        cache=cache,
        inputs=inputs,
        tools=tools,
        refresh=optional_string(raw, "refresh", label),
    )


def _parse_sarif_fields(
    raw: Mapping[str, object], command: str | None, plugin: str | None, label: str
) -> tuple[bool, tuple[int, ...]]:
    sarif = raw.get("sarif", False)
    if not isinstance(sarif, bool):
        raise ProjectConfigError(f"{label}.sarif must be a boolean")
    if sarif and plugin is not None:
        raise ProjectConfigError(f"{label} declares both sarif and a plugin")
    has_placeholder = command is not None and "{sarif}" in command
    if sarif and not has_placeholder:
        raise ProjectConfigError(f"{label}.command must contain {{sarif}} when sarif is true")
    if has_placeholder and not sarif:
        raise ProjectConfigError(f"{label}.command contains {{sarif}} but sarif is not true")
    if "ok_exit_codes" not in raw:
        if sarif:
            raise ProjectConfigError(f"{label}.ok_exit_codes is required when sarif is true")
        return sarif, DEFAULT_OK_EXIT_CODES
    if not sarif:
        raise ProjectConfigError(f"{label}.ok_exit_codes requires sarif = true")
    return sarif, _int_list(raw["ok_exit_codes"], f"{label}.ok_exit_codes")


def _int_list(value: object, label: str) -> tuple[int, ...]:
    if _is_object_list(value):
        numbers = tuple(item for item in value if type(item) is int)
        if len(numbers) == len(value):
            return numbers
    raise ProjectConfigError(f"{label} must be an array of integers")


def _parse_levels(value: object, checks: Mapping[str, CheckSpec]) -> dict[str, LevelSpec]:
    if value is None:
        return {}
    levels: dict[str, LevelSpec] = {}
    for name, level_value in toml_table(value, "levels").items():
        label = f"levels.{name}"
        raw = toml_table(level_value, label)
        trigger = raw.get("trigger")
        if not isinstance(trigger, str) or trigger not in TRIGGERS:
            raise ProjectConfigError(f"{label}.trigger names an unknown trigger: {trigger!r}")
        listed = string_list(raw.get("checks"), f"{label}.checks")
        for check_id in listed:
            if check_id not in checks:
                raise ProjectConfigError(f"{label}.checks lists an unknown check: {check_id}")
        gate = raw.get("gate")
        if gate is not None and (not isinstance(gate, str) or gate not in CHECK_GATES):
            raise ProjectConfigError(f"{label}.gate must be block or advise, got {gate!r}")
        levels[name] = LevelSpec(
            name=name,
            trigger=trigger,
            budget=positive_int(raw.get("budget"), f"{label}.budget"),
            checks=listed,
            gate=gate,
            area=_parse_level_area(raw, trigger, label),
        )
    return levels


def _parse_level_area(raw: Mapping[str, object], trigger: str, label: str) -> str | None:
    area = optional_string(raw, "area", label)
    if trigger in AREA_TRIGGERS and area is None:
        raise ProjectConfigError(f"{label}.area is required for the {trigger} trigger")
    if trigger not in AREA_TRIGGERS and area is not None:
        raise ProjectConfigError(f"{label}.area is only for {' or '.join(AREA_TRIGGERS)} levels")
    return area


def _parse_ci(value: object, checks: Mapping[str, CheckSpec]) -> CiSpec:
    if value is None:
        return CiSpec()
    raw = toml_table(value, "ci")
    only_value = raw.get("only", [])
    if not _is_object_list(only_value):
        raise ProjectConfigError("ci.only must be an array of tables")
    only: list[CiOnly] = []
    for index, entry in enumerate(only_value):
        label = f"ci.only[{index}]"
        item = toml_table(entry, label)
        run = optional_string(item, "run", label)
        reason = optional_string(item, "reason", label)
        if not run or not reason:
            raise ProjectConfigError(f"{label} requires run and reason")
        only.append(CiOnly(run=run, reason=reason))
    listed = _parse_command_checks(raw.get("checks", []), "ci.checks", checks)
    return CiSpec(
        workflow=optional_string(raw, "workflow", "ci") or "",
        python=optional_string(raw, "python", "ci") or "",
        checks=listed,
        only=tuple(only),
        workflows=_parse_ci_workflows(raw.get("workflows")),
    )


def _parse_dimension(value: object, default: Dimension, label: str) -> Dimension:
    if value is None:
        return default
    for candidate in DIMENSIONS:
        if value == candidate:
            return candidate
    raise ProjectConfigError(f"{label} must be one of {', '.join(DIMENSIONS)}, got {value!r}")


def _parse_fidelity(value: object, default: Fidelity, label: str) -> Fidelity:
    if value is None:
        return default
    for candidate in FIDELITIES:
        if value == candidate:
            return candidate
    raise ProjectConfigError(f"{label} must be one of {', '.join(FIDELITIES)}, got {value!r}")


def _parse_disposition(value: object, label: str) -> Disposition | None:
    if value is None:
        return None
    for candidate in DISPOSITIONS:
        if value == candidate:
            return candidate
    raise ProjectConfigError(f"{label} must be one of {', '.join(DISPOSITIONS)}, got {value!r}")


def _parse_verification(value: object) -> VerificationConfig:
    if value is None:
        return VerificationConfig()
    raw = toml_table(value, "verification")
    for key in raw:
        if key not in {
            "trust_surface",
            "domains",
            "test_paths",
            "full_suite",
            "runners",
            "routing",
        }:
            raise ProjectConfigError(
                f"verification.{key} is an unknown key; "
                "use trust_surface, domains, test_paths, full_suite, runners or routing"
            )
    return VerificationConfig(
        trust_surface=_parse_trust_surface(raw.get("trust_surface")),
        domains=_parse_domains(raw.get("domains")),
        test_paths=_parse_test_paths(raw.get("test_paths")),
        full_suite=_parse_full_suite_mode(raw.get("full_suite")),
    )


def _parse_test_paths(value: object) -> tuple[str, ...]:
    if value is None:
        return DEFAULT_TEST_PATHS
    label = "verification.test_paths"
    paths = string_list(value, label)
    if not paths:
        raise ProjectConfigError(f"{label} must not be empty")
    for pattern in paths:
        message = invalid_pattern(pattern)
        if message is not None:
            raise ProjectConfigError(f"{label} pattern {pattern!r}: {message}")
    return tuple(paths)


def _parse_full_suite_mode(value: object) -> Literal["ci", "local"] | None:
    if value is None:
        return None
    if value == "ci":
        return "ci"
    if value == "local":
        return "local"
    raise ProjectConfigError(f'verification.full_suite must be "ci" or "local", got {value!r}')


def _parse_full_suite(
    verification: VerificationConfig,
    verify_config: Mapping[str, JsonObject],
    checks: Mapping[str, CheckSpec],
    levels: Mapping[str, LevelSpec],
    ci: CiSpec,
    evidence_adapter: str | None,
) -> VerificationConfig:
    """Read the suites that `verification.full_suite` moves, and check that the move is safe."""
    mode = verification.full_suite
    if mode is None:
        return verification
    key = f'verification.full_suite = "{mode}"'
    listed = verify_config.get("test-impacted", {}).get("full_suite")
    if not listed:
        raise ProjectConfigError(f"{key} needs [verify.test-impacted].full_suite")
    suites = string_list(listed, "verify.test-impacted.full_suite")
    if mode == "ci":
        if evidence_adapter is None:
            raise ProjectConfigError(
                f"{key} needs [merge_evidence], so that CI proves {', '.join(suites)}"
            )
        if "test-impacted" not in checks:
            raise ProjectConfigError(f"{key} needs a check named test-impacted")
        for suite in suites:
            if suite not in ci.checks:
                raise ProjectConfigError(f"{key}: ci.checks does not list {suite}")
    else:
        verified = {
            check
            for level in levels.values()
            if level.trigger == "phase-verify"
            for check in level.checks
        }
        for suite in suites:
            if suite not in verified:
                raise ProjectConfigError(f"{key}: no phase-verify level lists {suite}")
    return replace(verification, suites=suites)


def _parse_domains(value: object) -> dict[str, tuple[Dimension, ...]]:
    domains: dict[str, tuple[Dimension, ...]] = dict(DEFAULT_DOMAIN_PROFILES)
    if value is None:
        return domains
    raw = toml_table(value, "verification.domains")
    for domain, entry in raw.items():
        label = f"verification.domains.{domain}"
        table = toml_table(entry, label)
        for key in table:
            if key != "expected_dimensions":
                raise ProjectConfigError(
                    f"{label} has an unknown key: {key}; use expected_dimensions"
                )
        dims_value = table.get("expected_dimensions")
        if dims_value is None:
            raise ProjectConfigError(f"{label}.expected_dimensions is required")
        dims_raw = string_list(dims_value, f"{label}.expected_dimensions")
        parsed: list[Dimension] = []
        for item in dims_raw:
            parsed.append(_parse_dimension(item, "behavior", f"{label}.expected_dimensions"))
        domains[domain] = tuple(dict.fromkeys(parsed))
    return domains


def _parse_trust_surface(value: object) -> TrustSurfaceSpec:
    if value is None:
        return TrustSurfaceSpec()
    raw = toml_table(value, "verification.trust_surface")
    for key in raw:
        if key != "paths":
            raise ProjectConfigError(
                f"verification.trust_surface has an unknown key: {key}; use paths"
            )
    paths_value = raw.get("paths")
    if paths_value is None:
        return TrustSurfaceSpec()
    paths = string_list(paths_value, "verification.trust_surface.paths")
    if not all(item.strip() for item in paths):
        raise ProjectConfigError("verification.trust_surface.paths must not contain empty strings")
    deduped = list(dict.fromkeys(paths))
    if CONFIG_PATH not in deduped:
        deduped.append(CONFIG_PATH)
    return TrustSurfaceSpec(paths=tuple(deduped))


def _parse_ci_workflows(value: object) -> dict[str, str]:
    if value is None:
        return {}
    workflows: dict[str, str] = {}
    for trigger, path in toml_table(value, "ci.workflows").items():
        if trigger not in CI_WORKFLOW_TRIGGERS:
            raise ProjectConfigError(
                f"ci.workflows has an unknown key: {trigger}; "
                f"use {' or '.join(CI_WORKFLOW_TRIGGERS)}"
            )
        if not isinstance(path, str) or not path.strip():
            raise ProjectConfigError(f"ci.workflows.{trigger} must be a non-empty string")
        workflows[trigger] = path
    return workflows


def _is_object_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def optional_string(raw: Mapping[str, object], key: str, label: str) -> str | None:
    value = raw.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ProjectConfigError(f"{label}.{key} must be a non-empty string")
    return value


def positive_int(value: object, label: str) -> int:
    if type(value) is not int or value <= 0:
        raise ProjectConfigError(f"{label} must be a positive integer")
    return value


def toml_table(value: object, label: str) -> Mapping[str, object]:
    if not is_string_mapping(value):
        raise ProjectConfigError(f"{label} must be a TOML table")
    return value


def load_toml(text: str) -> object:
    import tomllib

    return tomllib.loads(text)


def is_string_mapping(value: object) -> TypeGuard[Mapping[str, object]]:
    return isinstance(value, dict) and all(
        isinstance(key, str)
        for key in value  # pyright: ignore[reportUnknownVariableType]  # TOML parser keys are dynamic until validated.
    )


def _parse_verify_config(verify: Mapping[str, object]) -> Mapping[str, JsonObject]:
    return {
        plugin_id: _json_object(value, f"verify.{plugin_id}")
        for plugin_id, value in verify.items()
        if plugin_id != "replay"
    }


def _parse_merge_evidence(value: object) -> tuple[str | None, JsonObject]:
    if value is None:
        return None, {}
    raw = toml_table(value, "merge_evidence")
    adapter = raw.get("adapter")
    if not isinstance(adapter, str) or not adapter.strip():
        raise ProjectConfigError("merge_evidence.adapter must be a non-empty plugin id")
    return adapter, _json_object(raw.get("config", {}), "merge_evidence.config")


def _parse_land_config(value: object) -> JsonObject:
    if value is None:
        return {}
    raw = toml_table(value, "land")
    config = raw.get("config", {})
    return _json_object(config, "land.config")


def _json_object(value: object, label: str) -> JsonObject:
    raw = toml_table(value, label)
    return {key: _json_value(item, f"{label}.{key}") for key, item in raw.items()}


def _json_value(value: object, label: str) -> JsonValue:
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, list):
        return [_json_value(item, label) for item in value]  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]  # TOML values are dynamic until validated.
    if is_string_mapping(value):
        result: JsonObject = {}
        for key, item in value.items():
            result[key] = _json_value(item, f"{label}.{key}")
        return result
    if isinstance(value, dict):
        raise ProjectConfigError(f"{label} contains a non-string key")
    raise ProjectConfigError(f"{label} must contain only JSON values")


def _parse_replay_technique(value: object) -> str:
    if value is None:
        return "unit"
    raw = toml_table(value, "verify.replay")
    technique = raw.get("technique", "unit")
    if not isinstance(technique, str) or not technique:
        raise ProjectConfigError("verify.replay.technique must be a non-empty plugin id")
    return technique


def _parse_small_wave_budget(execute: Mapping[str, object]) -> int:
    value = execute.get("small_wave_budget_minutes", DEFAULT_SMALL_WAVE_BUDGET_MINUTES)
    if type(value) is not int or value < 0:
        raise ProjectConfigError("execute.small_wave_budget_minutes must be a non-negative integer")
    return value


def _parse_lone_task_inline(execute: Mapping[str, object]) -> int:
    value = execute.get("lone_task_inline_minutes", DEFAULT_LONE_TASK_INLINE_MINUTES)
    if type(value) is not int or value < 0:
        raise ProjectConfigError("execute.lone_task_inline_minutes must be a non-negative integer")
    return value


def _parse_land_adapter(value: object) -> str:
    if value is None:
        return "none"
    raw = toml_table(value, "land")
    adapter = raw.get("adapter", "none")
    if not isinstance(adapter, str) or not adapter:
        raise ProjectConfigError("land.adapter must be a non-empty plugin id")
    return adapter


def _parse_merge_timeout(value: object, job_timeout_s: int) -> int:
    if value is None:
        return job_timeout_s
    raw = toml_table(value, "land")
    if "merge_timeout_s" not in raw:
        return job_timeout_s
    return positive_int(raw.get("merge_timeout_s"), "land.merge_timeout_s")


def _parse_queue_timeout(value: object, job_timeout_s: int) -> int:
    raw = _queue_table(value)
    if raw is None or "shutdown_timeout_s" not in raw:
        return job_timeout_s
    return positive_int(raw.get("shutdown_timeout_s"), "queue.shutdown_timeout_s")


def parse_queue_parallel(value: object, label: str = "queue.parallel") -> int:
    if type(value) is not int or not 1 <= value <= MAX_PARALLEL:
        raise ProjectConfigError(f"{label} must be an integer from 1 to {MAX_PARALLEL}")
    return value


def _parse_queue_parallel(value: object) -> int:
    raw = _queue_table(value)
    if raw is None or "parallel" not in raw:
        return DEFAULT_QUEUE_PARALLEL
    return parse_queue_parallel(raw.get("parallel"))


def _queue_table(value: object) -> Mapping[str, object] | None:
    if value is None:
        return None
    raw = toml_table(value, "queue")
    keys = tuple(field.name for field in QUEUE_FIELDS)
    for key in raw:
        if key not in keys:
            raise ProjectConfigError(f"queue has an unknown key: {key}; use {', '.join(keys)}")
    return raw


def _parse_land_policy(
    value: object, key: Literal["merge", "ui", "milestone"]
) -> Literal["human", "auto"]:
    if value is None:
        return "human"
    raw = toml_table(value, "land")
    policy = raw.get(key, "human")
    if policy == "human":
        return "human"
    if policy == "auto":
        return "auto"
    raise ProjectConfigError(f"land.{key} must be human or auto")


def string_list(value: object, label: str) -> tuple[str, ...]:
    if not _is_string_list(value):
        raise ProjectConfigError(f"{label} must be a list of strings")
    return tuple(value)


def _is_string_list(value: object) -> TypeGuard[list[str]]:
    return isinstance(value, list) and all(
        isinstance(item, str)
        for item in value  # pyright: ignore[reportUnknownVariableType]  # TOML parser values are dynamic until validated.
    )


def executor_settings_at(root: Path | str) -> ExecutorSettings:
    path = Path(root) / CONFIG_PATH
    if not path.exists() and not path.is_symlink():
        return DEFAULT_EXECUTOR_SETTINGS
    return load_project_config(root).executor_settings

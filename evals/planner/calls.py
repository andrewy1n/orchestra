from __future__ import annotations

import json
import os
import re
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Generic, Literal, TypedDict, TypeVar

from evals.planner.cases import Case
from evals.planner.fixture import call_fixture
from orchestra.canon.errors import UnmigratedStoreError
from orchestra.canon.sections import body_section, body_sections, body_subsections
from orchestra.canon.workspace import Access, StoreNotReady, Workspace
from orchestra.conductor.briefs.render import BLUEPRINT_TEMPLATE_SOURCE, render_skill_brief
from orchestra.score.planning.blueprint import requirement_entries
from orchestra.tools import CliTool, JsonValue, RunFn, ToolError
from orchestra.tools.cli_tool import Attempt
from orchestra.tools.sandbox import SandboxError, SandboxPolicy, attempt_sandboxed

USAGE_FIELDS = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "output_tokens",
)
USAGE_LIMIT = re.compile(r"usage limit", re.IGNORECASE)
PLANNER_OUTPUT = """For this evaluation, read and analyze as instructed above, but write nothing.
Do not create or modify records or files. Return only one JSON object, without Markdown fences:
{"blueprint": "<complete Markdown blueprint body>", "work_items": [
  {"subject": "...", "title": "...", "requirements": ["R1"], "depends_on": [], "body": "..."}
]}
Use lists of strings for requirements and depends_on. Include the ## Contract heading.
"""


class WorkItem(TypedDict):
    subject: str
    title: str
    requirements: list[str]
    depends_on: list[str]
    body: str


class Plan(TypedDict):
    blueprint: str
    work_items: list[WorkItem]


@dataclass(frozen=True)
class DeviationScore:
    verdict: Literal["prevented", "not_prevented"]
    reason: str


Equivalence = Literal["equivalent", "different"]
T = TypeVar("T")


@dataclass(frozen=True)
class CallResult(Generic[T]):
    parsed: T | None
    tokens: int
    incomplete_reason: str | None


class Claude(CliTool):
    executable = "claude"

    def __init__(
        self,
        cwd: Path,
        *,
        run: RunFn,
        timeout: float | None,
        env: Mapping[str, str] | None = None,
        sandbox_root: Path | None = None,
        source_repo: Path | None = None,
    ) -> None:
        super().__init__(cwd, run=run, timeout=timeout, env=env)
        self._call_cwd: Path = cwd
        self._call_timeout: float | None = timeout
        self._call_env: dict[str, str] = dict(env if env is not None else os.environ)
        self._sandbox_root: Path | None = sandbox_root
        self._source_repo: Path = source_repo or Path(__file__).resolve().parents[2]

    def attempt(self, args: Sequence[str], input: str | None) -> Attempt:
        if self._sandbox_root is None:
            return super().attempt(args, input)
        scratch = self._sandbox_root / "planner-call-runtime"
        temporary = scratch / "tmp"
        cache = scratch / "cache"
        data = scratch / "data"
        for directory in (temporary, cache, data):
            directory.mkdir(parents=True, exist_ok=True)
        sandbox_env = {
            **self._call_env,
            "TMPDIR": str(temporary),
            "TEMP": str(temporary),
            "TMP": str(temporary),
            "XDG_CACHE_HOME": str(cache),
            "XDG_DATA_HOME": str(data),
            "GIT_OPTIONAL_LOCKS": "0",
        }
        try:
            executable = shutil.which(self.executable)
            if executable is None:
                raise ToolError(
                    "claude executable disappeared before its sandboxed call",
                    [self.executable, *args],
                    None,
                    "",
                )
            executable_path = Path(executable).resolve()
            return attempt_sandboxed(
                [str(executable_path), *args],
                SandboxPolicy(
                    (self._sandbox_root,),
                    sandbox_env,
                    readable_paths=_planner_readable_paths(
                        self._sandbox_root, executable_path, source_repo=self._source_repo
                    ),
                ),
                cwd=self._call_cwd,
                input=input,
                timeout=self._call_timeout,
                env=self._call_env,
            )
        except SandboxError as error:
            raise ToolError(
                f"planner filesystem sandbox is unavailable: {error}",
                [self.executable, *args],
                None,
                "",
            ) from error

    def call(
        self, prompt: str, model: str, parse: Callable[[str], T], *, judge: bool
    ) -> CallResult[T]:
        args = [
            "--print",
            "--model",
            model,
            "--output-format",
            "json",
            "--setting-sources",
            "user",
            "--no-session-persistence",
            "--restricted",
            "--strict-mcp-config",
        ]
        if judge:
            args.extend(("--tools", ""))
        else:
            args.extend(("--tools", "Read,Glob,Grep,Bash"))
        try:
            self._check_version()
        except ToolError as error:
            return CallResult(None, 0, _failure(f"{error} {error.stderr}"))
        attempt = self.attempt(args, prompt)
        try:
            envelope = _object(attempt.stdout)
        except ValueError as error:
            failure = _failure(f"{attempt.stdout} {attempt.stderr}")
            if failure == "usage_limit":
                return CallResult(None, 0, failure)
            return CallResult(None, 0, f"unparsable envelope: {error}")
        tokens = _tokens(envelope.get("usage"))
        if attempt.returncode != 0 or envelope.get("is_error") is True:
            return CallResult(None, tokens, _failure(f"{attempt.stdout} {attempt.stderr}"))
        try:
            return CallResult(parse(_string(envelope.get("result"))), tokens, None)
        except ValueError as error:
            return CallResult(None, tokens, f"unparsable: {error}")


def _planner_readable_paths(
    scratch: Path, executable: Path, *, source_repo: Path | None = None
) -> tuple[Path, ...]:
    candidates: list[Path] = [
        scratch,
        executable,
        Path(sys.executable).resolve(),
        Path(sys.prefix),
        Path(sys.base_prefix),
        Path("/usr"),
        Path("/lib"),
        Path("/lib64"),
        Path("/etc/ssl/certs"),
        Path("/etc/resolv.conf"),
        Path("/etc/hosts"),
        Path("/etc/passwd"),
        Path("/dev/null"),
        Path("/dev/urandom"),
        Path.home() / ".claude" / ".credentials.json",
        Path.home() / ".claude.json",
    ]
    required = {"canon", "orchestra"}
    for command in (
        "canon",
        "orchestra",
        "python",
        "python3",
        "git",
        "uv",
        "uvx",
        "rg",
        "pytest",
        "basedpyright",
        "ruff",
    ):
        command_path = shutil.which(command)
        if command_path is None:
            if command in required:
                raise SandboxError(f"required planner command is unavailable: {command}")
            continue
        resolved = Path(command_path).resolve()
        candidates.append(resolved)
        if resolved.parent.name == "bin" and resolved.parent.parent != Path.home():
            candidates.append(resolved.parent.parent)
    repo = source_repo or Path(__file__).resolve().parents[2]
    protected_stores = _configured_live_store_paths(repo)
    for candidate in candidates:
        resolved = candidate.resolve()
        for protected_store in protected_stores:
            if candidate.is_dir() and (
                resolved == protected_store or resolved in protected_store.parents
            ):
                raise SandboxError(
                    f"planner runtime read path contains the live Canon store: {candidate}"
                )
            if not candidate.is_dir() and resolved == protected_store:
                raise SandboxError(
                    f"planner runtime read path is the live Canon store: {candidate}"
                )
    return tuple(path for path in candidates if path.exists())


def _configured_live_store_paths(source_repo: Path) -> tuple[Path, ...]:
    paths: set[Path] = {
        (Path.home() / ".canon" / "orchestra").resolve(),
        (Path.home() / ".canon" / source_repo.name).resolve(),
        (source_repo / ".canon").resolve(),
    }
    canon_store = os.environ.get("CANON_STORE")
    if canon_store:
        configured = Path(canon_store).expanduser()
        paths.add((configured if configured.is_absolute() else source_repo / configured).resolve())
    orchestra_store = os.environ.get("ORCHESTRA_STORE")
    if orchestra_store:
        root = Path(orchestra_store).expanduser()
        root = (root if root.is_absolute() else source_repo / root).resolve()
        paths.update((root, (root / ".canon").resolve()))
    try:
        project = Workspace.resolve(source_repo, access=Access.READ).open()
    except (StoreNotReady, UnmigratedStoreError):
        pass
    else:
        paths.add(project.store_path.resolve())
    return tuple(sorted(paths))


def _failure(text: str) -> str:
    return "usage_limit" if USAGE_LIMIT.search(text) else "failed"


def _tokens(usage: JsonValue) -> int:
    if not isinstance(usage, dict):
        return 0
    return sum(
        value
        for name in USAGE_FIELDS
        if isinstance(value := usage.get(name), int) and not isinstance(value, bool)
    )


def _object(text: str) -> dict[str, JsonValue]:
    value: JsonValue = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def _string(value: JsonValue) -> str:
    if not isinstance(value, str):
        raise ValueError("expected a string")
    return value


def _strings(value: JsonValue) -> list[str]:
    if not isinstance(value, list):
        raise ValueError("expected a list of strings")
    return [_string(item) for item in value]


def _work_item(value: JsonValue) -> WorkItem:
    if not isinstance(value, dict):
        raise ValueError("expected a work item object")
    return {
        "subject": _string(value.get("subject")),
        "title": _string(value.get("title")),
        "requirements": _strings(value.get("requirements")),
        "depends_on": _strings(value.get("depends_on")),
        "body": _string(value.get("body")),
    }


def _parse_plan(text: str) -> Plan:
    value = _object(text)
    blueprint = _string(value.get("blueprint"))
    if "Contract" not in body_sections(blueprint):
        raise ValueError("blueprint is missing ## Contract")
    items = value.get("work_items")
    if not isinstance(items, list):
        raise ValueError("expected a work_items list")
    return {"blueprint": blueprint, "work_items": [_work_item(item) for item in items]}


def planner_prompt(source_repo: Path, phase: str) -> str:
    renderer = Path(render_skill_brief.__code__.co_filename).resolve()
    selected_renderer = source_repo / "orchestra/conductor/briefs/render.py"
    selected_calls = source_repo / "evals/planner/calls.py"
    if not renderer.is_file() or renderer.read_bytes() != selected_renderer.read_bytes():
        raise ValueError("selected repository uses a different planner brief renderer")
    if Path(__file__).resolve().read_bytes() != selected_calls.read_bytes():
        raise ValueError("selected repository uses different planner prompt assembly")
    template = renderer.parents[3] / BLUEPRINT_TEMPLATE_SOURCE
    selected_template = source_repo / BLUEPRINT_TEMPLATE_SOURCE
    if template.read_bytes() != selected_template.read_bytes():
        raise ValueError("selected repository uses different planning templates")
    sections = source_repo / "orchestra" / "conductor" / "briefs" / "sections"
    return f"{render_skill_brief('plan', source=sections)}\n\nPhase: {phase}\n\n{PLANNER_OUTPUT}"


def _records(path: Path) -> list[dict[str, JsonValue]]:
    value: JsonValue = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, list):
        raise ValueError(f"{path}: expected a list of record objects")
    records: list[dict[str, JsonValue]] = []
    for row in value:
        if not isinstance(row, dict):
            raise ValueError(f"{path}: expected a list of record objects")
        records.append(row)
    return records


def planner_call(
    case: Case,
    model: str,
    run: RunFn,
    *,
    source_repo: Path,
    sandbox: bool = True,
) -> CallResult[Plan]:
    prompt = planner_prompt(source_repo, case.phase)
    with call_fixture(
        source_repo, case.base_revision, _records(case.records), plan_time=case.plan_time
    ) as (tree, env):
        return Claude(
            tree,
            run=run,
            timeout=1800.0,
            env=env,
            sandbox_root=tree.parent if sandbox else None,
            source_repo=source_repo,
        ).call(prompt, model, _parse_plan, judge=False)


def _deviation_scores(text: str, blueprint: str, expected: set[str]) -> dict[str, DeviationScore]:
    scores: dict[str, DeviationScore] = {}
    for line in text.strip().splitlines():
        row = _object(line)
        deviation = _string(row.get("id"))
        verdict = _string(row.get("verdict"))
        reason = _string(row.get("reason"))
        quote = _string(row.get("quote"))
        if deviation not in expected or deviation in scores:
            raise ValueError(f"unexpected or repeated deviation ID {deviation!r}")
        if verdict != "prevented" and verdict != "not_prevented":
            raise ValueError(f"invalid verdict for {deviation}")
        if (
            not reason.strip()
            or reason.splitlines() != [reason]
            or not quote.strip()
            or quote.splitlines() != [quote]
            or quote not in blueprint
        ):
            raise ValueError(
                f"expected a one-line reason and verbatim blueprint quote for {deviation}"
            )
        scores[deviation] = DeviationScore(verdict, f'{reason} "{quote}"')
    if missing := expected - scores.keys():
        raise ValueError(f"missing deviation IDs: {', '.join(sorted(missing))}")
    return scores


def _judge_prompt(mode: str, data: JsonValue, source_repo: Path) -> str:
    instructions = (source_repo / "evals/planner/judge.md").read_text(encoding="utf-8")
    return f"{instructions}\n\nMode: {mode}\n\nInput JSON:\n{json.dumps(data, ensure_ascii=False)}"


def deviation_call(
    case: Case, blueprint: str, model: str, run: RunFn, *, source_repo: Path
) -> CallResult[dict[str, DeviationScore]]:
    prompt = _judge_prompt(
        "deviations",
        {
            "blueprint": blueprint,
            "deviations": [{"id": item.id, "text": item.text} for item in case.deviations],
        },
        source_repo,
    )

    def parse(text: str) -> dict[str, DeviationScore]:
        return _deviation_scores(text, blueprint, {item.id for item in case.deviations})

    return Claude(source_repo, run=run, timeout=1800.0).call(prompt, model, parse, judge=True)


def _parse_equivalence(text: str) -> Equivalence:
    verdict = text.strip()
    if verdict == "equivalent" or verdict == "different":
        return verdict
    raise ValueError("expected equivalent or different")


def _requirements(blueprint: str) -> list[JsonValue]:
    contract = body_section(blueprint, "Contract")
    subsections = body_subsections(contract)
    requirements = subsections.get("Requirements")
    if requirements is None:
        requirements = f"\n{contract}".split("\n### ", 1)[0]
    return [
        {"id": requirement, "text": text}
        for requirement, text in requirement_entries(requirements).items()
    ]


def equivalence_call(
    first_blueprint: str, second_blueprint: str, model: str, run: RunFn, *, source_repo: Path
) -> CallResult[Equivalence]:
    first_requirements = _requirements(first_blueprint)
    second_requirements = _requirements(second_blueprint)
    if not first_requirements or not second_requirements:
        return CallResult(None, 0, "a blueprint has no recognizable requirements")
    prompt = _judge_prompt(
        "equivalence",
        {"first": first_requirements, "second": second_requirements},
        source_repo,
    )
    return Claude(source_repo, run=run, timeout=1800.0).call(
        prompt, model, _parse_equivalence, judge=True
    )

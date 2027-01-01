"""Run a job with `codex exec`."""

from __future__ import annotations

import base64
import json
import os
import re
from collections.abc import Generator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import ClassVar

from PIL import Image, ImageChops, ImageStat

from orchestra.canon.job import JOB_ENV
from orchestra.conductor.agents.base import CliAdapter, Reply, is_array, is_object
from orchestra.conductor.agents.types import AgentJob
from orchestra.config.providers import ModelCatalog, ProviderDiscovery, SignInState
from orchestra.tools.cli_tool import CliTool, read_json

_SESSION_FIELDS = "payload"
_THREAD_ID = re.compile(r"[A-Za-z0-9-]+")
_TOOL_OUTPUTS = ("custom_tool_call_output", "function_call_output")
_PERCENT = re.compile(rb"%([0-9A-Fa-f]{2})")
_BASE64 = re.compile(r"[A-Za-z0-9+/]+={0,2}")
_SIGNATURES = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF8")
_THUMBNAIL = (96, 96)
_SIMILAR = 4.0


def _cache_directory() -> Path:
    configured = os.environ.get("XDG_CACHE_HOME")
    return Path(configured) if configured else Path.home() / ".cache"


def _overrides() -> list[str]:
    roots = json.dumps([str(_cache_directory())], ensure_ascii=False)
    values = (
        f'shell_environment_policy.set.{JOB_ENV}="1"',
        "sandbox_workspace_write.network_access=true",
        f"sandbox_workspace_write.writable_roots={roots}",
    )
    return [argument for value in values for argument in ("-c", value)]


def _tokens(usage: object) -> int | None:
    if not is_object(usage):
        return None
    counts = [
        value for name in ("input_tokens", "output_tokens") if type(value := usage.get(name)) is int
    ]
    return sum(counts) if counts else None


def _message(value: object) -> str:
    message = value.get("message") if is_object(value) else None
    return message if isinstance(message, str) else ""


class _Codex(CliTool):
    executable: ClassVar[str] = "codex"


class CodexAdapter(CliAdapter):
    name: ClassVar[str] = "codex"
    cli: ClassVar[type[CliTool]] = _Codex

    def discover(self, cwd: Path) -> ProviderDiscovery:
        missing = self.missing_executable()
        if missing is not None:
            return missing
        sign_in, sign_in_reason = self._sign_in(cwd)
        return ProviderDiscovery(
            installed=True,
            sign_in=sign_in,
            login_instruction="codex login",
            models=self._models(cwd),
            sign_in_reason=sign_in_reason,
        )

    def _sign_in(self, cwd: Path) -> tuple[SignInState, str | None]:
        args = ["login", "status"]
        attempt = self.run_discovery(cwd, args)
        if attempt.timed_out or attempt.returncode is None:
            reason = self.discovery_failure_reason(args, attempt)
            return "unavailable", reason or "codex login status failed"
        if attempt.returncode == 0:
            return "signed-in", None
        combined = f"{attempt.stdout}\n{attempt.stderr}".lower()
        if "not logged in" in combined:
            return "signed-out", None
        reason = self.discovery_failure_reason(args, attempt)
        return "unavailable", reason or f"codex exited with code {attempt.returncode}"

    def _models(self, cwd: Path) -> ModelCatalog:
        args = ["debug", "models"]
        command = "codex debug models"
        attempt = self.run_discovery(cwd, args)
        reason = self.discovery_failure_reason(args, attempt)
        if reason is not None:
            return ModelCatalog.unavailable(reason)
        parsed = read_json(attempt.stdout)
        entries = parsed.get("models") if is_object(parsed) else None
        if not is_array(entries):
            return ModelCatalog.unavailable(f"{command} printed unparseable output")
        models: list[str] = []
        seen: set[str] = set()
        for entry in entries:
            if not is_object(entry):
                return ModelCatalog.unavailable(f"{command} printed unparseable output")
            if entry.get("visibility") == "hide":
                continue
            slug = entry.get("slug")
            if not isinstance(slug, str) or not slug:
                return ModelCatalog.unavailable(f"{command} printed unparseable output")
            if slug not in seen:
                seen.add(slug)
                models.append(slug)
        return ModelCatalog.available(tuple(models))

    def arguments(self, job: AgentJob, prompt: str) -> list[str]:
        args = ["exec", "--json", "--ignore-user-config", "-C", str(job.cwd)]
        if job.model:
            args += ["--model", job.model]
        for directory in job.extra_dirs:
            args += ["--add-dir", str(directory)]
        if job.sandbox:
            args += [
                "--sandbox",
                "danger-full-access",
                "-c",
                f'shell_environment_policy.set.{JOB_ENV}="1"',
            ]
            return [*args, "-"]
        args += ["--sandbox", "read-only" if job.tools == "read-only" else "workspace-write"]
        return [*args, *_overrides(), "-"]

    @contextmanager
    def sandbox_context(
        self, job: AgentJob, scratch: Path, env: Mapping[str, str]
    ) -> Generator[tuple[Sequence[Path], Mapping[str, str]]]:
        codex_home = _codex_home(env)
        yield (codex_home,) if codex_home.exists() else (), {}

    def read(self, stdout: str, job: AgentJob) -> Reply | None:
        text: str | None = None
        error: str | None = None
        completed = False
        tokens: int | None = None
        thread_id: str | None = None
        for line in stdout.split("\n"):
            event = read_json(line)
            if not is_object(event):
                continue
            kind = event.get("type")
            item = event.get("item")
            if kind == "thread.started":
                found_id = event.get("thread_id")
                thread_id = found_id if isinstance(found_id, str) else thread_id
            if kind == "item.completed" and is_object(item) and item.get("type") == "agent_message":
                found = item.get("text")
                text = found if isinstance(found, str) else text
            elif kind == "turn.completed":
                completed, error = True, None
                tokens = _tokens(event.get("usage"))
            elif kind == "turn.failed":
                completed, error = False, _message(event.get("error"))
            elif kind == "error":
                error = _message(event)
        paths = (
            _session_opened_paths(thread_id, job.cwd) if thread_id and job.role == "review" else ()
        )
        if error is not None:
            return Reply(error, True, opened_paths=paths)
        if completed and text is not None:
            return Reply(text, False, tokens, opened_paths=paths)
        return None


def _codex_home(env: Mapping[str, str]) -> Path:
    return Path(env["CODEX_HOME"]) if env.get("CODEX_HOME") else Path.home() / ".codex"


def _session_entries(thread_id: str) -> list[tuple[object, dict[str, object]]]:
    sessions = _codex_home(os.environ) / "sessions"
    if not _THREAD_ID.fullmatch(thread_id) or not sessions.is_dir():
        return []
    entries: list[tuple[object, dict[str, object]]] = []
    for path in sorted(sessions.glob(f"**/rollout-*-{thread_id}.jsonl"))[-1:]:
        for line in path.read_text(encoding="utf-8").split("\n"):
            event = read_json(line)
            if not is_object(event):
                continue
            fields = event.get(_SESSION_FIELDS)
            if is_object(fields):
                entries.append((event.get("type"), fields))
    return entries


def _uri_path(uri: object) -> str | None:
    if not isinstance(uri, str) or not uri.startswith("file:///"):
        return None
    encoded = uri.removeprefix("file://").encode("utf-8")
    decoded = _PERCENT.sub(lambda match: bytes.fromhex(match[1].decode("ascii")), encoded)
    return os.fsdecode(decoded)


def _call_path(arguments: object, cwd: Path) -> str | None:
    fields = read_json(arguments) if isinstance(arguments, str) else arguments
    path = fields.get("path") if is_object(fields) else None
    return str(cwd / path) if isinstance(path, str) and path else None


def _emitted_images(output: object) -> list[bytes]:
    if not is_array(output):
        return []
    images: list[bytes] = []
    for item in output:
        if not is_object(item) or item.get("type") != "input_image":
            continue
        url = item.get("image_url")
        if not isinstance(url, str):
            continue
        header, _, data = url.partition(",")
        if (
            header.startswith("data:")
            and header.endswith(";base64")
            and len(data) % 4 == 0
            and _BASE64.fullmatch(data)
        ):
            images.append(base64.b64decode(data))
    return images


@dataclass(frozen=True)
class _Picture:
    size: tuple[int, int]
    thumbnail: Image.Image


def _picture(data: bytes) -> _Picture | None:
    webp = data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if not webp and not data.startswith(_SIGNATURES):
        return None
    with closing(Image.open(BytesIO(data))) as image:
        limit = Image.MAX_IMAGE_PIXELS
        if limit is not None and image.width * image.height > limit:
            return None
        thumbnail = image.convert("RGB").resize(_THUMBNAIL, Image.Resampling.BILINEAR)
        return _Picture(image.size, thumbnail)


def _distance(source: _Picture, shown: _Picture) -> float | None:
    (width, height), (shown_width, shown_height) = source.size, shown.size
    if shown_width > width or shown_height > height:
        return None
    expected = height * shown_width / width
    if abs(expected - shown_height) > max(2.0, 0.02 * expected):
        return None
    difference = ImageChops.difference(source.thumbnail, shown.thumbnail)
    distance = sum(ImageStat.Stat(difference).mean) / 3
    return distance if distance <= _SIMILAR else None


def _matched(viewed: Sequence[tuple[str, bytes]], emitted: Sequence[bytes]) -> list[str]:
    """Pair each emitted image with the viewed file it came from, allowing for resizing."""
    remaining = list(viewed)
    found: list[str] = []
    unmatched: list[bytes] = []
    for image in emitted:
        exact = next((entry for entry in remaining if entry[1] == image), None)
        if exact is None:
            unmatched.append(image)
            continue
        remaining.remove(exact)
        found.append(exact[0])
    order = [path for path, _ in viewed]
    if not unmatched or not remaining:
        return sorted(found, key=order.index)
    sources = [(path, picture) for path, data in remaining if (picture := _picture(data))]
    shown = [picture for image in unmatched if (picture := _picture(image))]
    pairs = sorted(
        (distance, left, right)
        for left, (_, source) in enumerate(sources)
        for right, picture in enumerate(shown)
        if (distance := _distance(source, picture)) is not None
    )
    used_sources: set[int] = set()
    used_shown: set[int] = set()
    for _, left, right in pairs:
        if left in used_sources or right in used_shown:
            continue
        used_sources.add(left)
        used_shown.add(right)
        found.append(sources[left][0])
    return sorted(found, key=order.index)


def _children(fields: dict[str, object], item: dict[str, object], thread_id: str) -> list[str]:
    if fields.get("type") == "collab_agent_spawn_end":
        child = fields.get("new_thread_id")
        return [child] if isinstance(child, str) else []
    if item.get("type") == "SubAgentActivity":
        child = item.get("agent_thread_id")
        return [child] if isinstance(child, str) else []
    if (
        item.get("type") == "CollabAgentToolCall"
        and item.get("tool") in ("spawn_agent", "spawnAgent")
        and item.get("sender_thread_id", thread_id) == thread_id
    ):
        receivers = item.get("receiver_thread_ids")
        states = item.get("agents_states")
        children = (
            [child for child in receivers if isinstance(child, str)] if is_array(receivers) else []
        )
        if is_object(states):
            children += list(states)
        return children
    return []


def _read_image(path: str) -> tuple[str, bytes] | None:
    image = Path(path)
    if "\0" in path or not image.is_file():
        return None
    return path, image.read_bytes()


def _session_opened_paths(thread_id: str, cwd: Path) -> tuple[str, ...]:
    """Credit each viewed image that a tool output returned to the model."""
    found: list[str] = []
    pending = [thread_id]
    seen: set[str] = set()
    while pending:
        current = pending.pop(0)
        if current in seen:
            continue
        seen.add(current)
        viewed: list[str] = []
        called: list[str] = []
        emitted: list[bytes] = []
        for kind, fields in _session_entries(current):
            if kind == "event_msg":
                item = fields.get("item") if fields.get("type") == "item_completed" else None
                item = item if is_object(item) else {}
                if item.get("type") == "ImageView" and (path := _uri_path(item.get("path"))):
                    viewed.append(path)
                pending += _children(fields, item, current)
            elif kind == "response_item":
                if fields.get("type") in _TOOL_OUTPUTS:
                    emitted += _emitted_images(fields.get("output"))
                elif (
                    fields.get("type") == "function_call"
                    and fields.get("name") == "view_image"
                    and (path := _call_path(fields.get("arguments"), cwd))
                ):
                    called.append(path)
        if not emitted:
            continue
        files = [entry for path in viewed or called if (entry := _read_image(path))]
        for path in _matched(files, emitted):
            if path not in found:
                found.append(path)
    return tuple(found)

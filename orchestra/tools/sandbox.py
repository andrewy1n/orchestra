"""OS-enforced write sandboxing for subprocesses (Linux Landlock and macOS Seatbelt)."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Literal

from orchestra.tools import _landlock_exec
from orchestra.tools._landlock_exec import landlock_abi
from orchestra.tools.cli_tool import Attempt, CliTool, LaunchHook
from orchestra.tools.errors import OrchestraError

SandboxBackend = Literal["landlock", "seatbelt"]

_LANDLOCK_EXEC_SCRIPT = Path(_landlock_exec.__file__).resolve()
_SEATBELT_EXECUTABLE = "/usr/bin/sandbox-exec"
_LINUX_DEVICES: tuple[Path, ...] = (
    Path("/dev/null"),
    Path("/dev/zero"),
    Path("/dev/full"),
    Path("/dev/tty"),
    Path("/dev/pts"),
    Path("/dev/ptmx"),
)


class SandboxError(OrchestraError, RuntimeError):
    """The host OS sandbox cannot be used."""


@dataclass(frozen=True)
class SandboxProbe:
    available: bool
    backend: SandboxBackend | None
    reason: str = ""


@dataclass(frozen=True)
class SandboxPolicy:
    """Paths a sandboxed command may write to or, when set, read from."""

    writable_paths: tuple[Path, ...]
    env: Mapping[str, str] = field(default_factory=lambda: {})
    readable_paths: tuple[Path, ...] | None = None
    pins: Mapping[Path, tuple[int, int]] = field(default_factory=lambda: {})


def probe_sandbox() -> SandboxProbe:
    """Report whether the current host provides an OS write sandbox."""
    if sys.platform.startswith("linux"):
        abi = landlock_abi()
        if abi is not None and abi >= 1:
            return SandboxProbe(True, "landlock")
        return SandboxProbe(
            False,
            None,
            "Linux Landlock is unavailable on this kernel (requires Linux >= 5.13 with Landlock enabled)",
        )
    if sys.platform == "darwin":
        if Path(_SEATBELT_EXECUTABLE).is_file() and os.access(_SEATBELT_EXECUTABLE, os.X_OK):
            return SandboxProbe(True, "seatbelt")
        return SandboxProbe(False, None, f"{_SEATBELT_EXECUTABLE} is missing or not executable")
    return SandboxProbe(False, None, f"OS sandbox is not supported on {sys.platform}")


def _escape_seatbelt(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _dedupe_paths(paths: Sequence[Path]) -> list[Path]:
    seen: set[str] = set()
    ordered: list[Path] = []
    for path in paths:
        for candidate in (path, path.resolve()):
            key = str(candidate)
            if key not in seen:
                seen.add(key)
                ordered.append(candidate)
    return ordered


def seatbelt_profile(
    writable_paths: Sequence[Path], readable_paths: Sequence[Path] | None = None
) -> str:
    """Build a macOS Seatbelt profile for the requested read and write paths."""
    rules: list[str] = [
        '    (literal "/dev/null")',
        '    (literal "/dev/zero")',
        '    (literal "/dev/full")',
        '    (literal "/dev/tty")',
        '    (literal "/dev/dtracehelper")',
        '    (regex #"^/dev/ttys[0-9]+$")',
    ]
    for path in _dedupe_paths(writable_paths):
        escaped = _escape_seatbelt(str(path))
        if path.is_file() and not path.is_dir():
            rules.append(f'    (literal "{escaped}")')
        else:
            rules.append(f'    (subpath "{escaped}")')
    allowed = "\n".join(rules)
    profile = (
        f"(version 1)\n(allow default)\n(deny file-write*)\n(allow file-write*\n{allowed}\n)\n"
    )
    if readable_paths is not None:
        read_rules: list[str] = []
        for path in _dedupe_paths((*readable_paths, *writable_paths)):
            escaped = _escape_seatbelt(str(path))
            if path.is_file() and not path.is_dir():
                read_rules.append(f'    (literal "{escaped}")')
            else:
                read_rules.append(f'    (subpath "{escaped}")')
        profile += "(deny file-read*)\n"
        profile += "\n".join(("(allow file-read*", *read_rules, ")")) + "\n"
    return profile


def _resolve_backend(backend: SandboxBackend | None) -> SandboxBackend:
    if backend is not None:
        return backend
    probe = probe_sandbox()
    if not probe.available or probe.backend is None:
        raise SandboxError(probe.reason or "OS sandbox is unavailable")
    return probe.backend


def _require_existing(paths: Sequence[Path]) -> None:
    missing = [str(path) for path in paths if not path.exists()]
    if missing:
        raise SandboxError(f"sandbox writable path does not exist: {', '.join(missing)}")


def _landlock_args(argv: Sequence[str], policy: SandboxPolicy) -> list[str]:
    paths = (*policy.writable_paths, *(policy.readable_paths or ()))
    _require_existing(paths)
    devices = tuple(device for device in _LINUX_DEVICES if device.exists())
    if policy.pins:
        unpinned = [str(path) for path in policy.writable_paths if path not in policy.pins]
        if unpinned:
            raise SandboxError(f"sandbox writable path is not pinned: {', '.join(unpinned)}")
        writable = [str(path) for path in dict.fromkeys((*policy.writable_paths, *devices))]
    else:
        writable = [str(path) for path in _dedupe_paths((*policy.writable_paths, *devices))]
    payload_data: dict[str, object] = {"writable": writable}
    if policy.pins:
        payload_data["pinned"] = [
            [str(path), device, inode] for path, (device, inode) in policy.pins.items()
        ]
    if policy.readable_paths is not None:
        payload_data["readable"] = [str(path) for path in policy.readable_paths]
    payload = json.dumps(payload_data, ensure_ascii=False)
    # `-I` omits cwd and PYTHONPATH so an agent-editable worktree cannot shadow the jailer.
    return ["-I", str(_LANDLOCK_EXEC_SCRIPT), payload, "--", *argv]


def _seatbelt_args(argv: Sequence[str], policy: SandboxPolicy) -> list[str]:
    paths = (*policy.writable_paths, *(policy.readable_paths or ()))
    _require_existing(paths)
    return ["-p", seatbelt_profile(policy.writable_paths, policy.readable_paths), "--", *argv]


def wrap_command(
    argv: Sequence[str],
    policy: SandboxPolicy,
    *,
    backend: SandboxBackend | None = None,
) -> list[str]:
    """Return the sandbox-wrapped argv for `argv` under `policy`."""
    chosen = _resolve_backend(backend)
    if chosen == "landlock":
        return [sys.executable, *_landlock_args(argv, policy)]
    return [_SEATBELT_EXECUTABLE, *_seatbelt_args(argv, policy)]


class _LandlockTool(CliTool):
    executable: ClassVar[str] = sys.executable


class _SeatbeltTool(CliTool):
    executable: ClassVar[str] = _SEATBELT_EXECUTABLE


def attempt_sandboxed(
    argv: Sequence[str],
    policy: SandboxPolicy,
    *,
    cwd: Path,
    input: str | None,
    timeout: float | None,
    env: Mapping[str, str],
    backend: SandboxBackend | None = None,
    launch: LaunchHook | None = None,
    output: Path | None = None,
    paused: Callable[[], bool] | None = None,
) -> Attempt:
    """Run `argv` inside the host OS write sandbox through `CliTool`."""
    chosen = _resolve_backend(backend)
    merged_env = {**env, **policy.env}
    if chosen == "landlock":
        tool: CliTool = _LandlockTool(cwd, timeout=timeout, env=merged_env)
        args = _landlock_args(argv, policy)
    else:
        tool = _SeatbeltTool(cwd, timeout=timeout, env=merged_env)
        args = _seatbelt_args(argv, policy)
    return tool.attempt_tree(args, input, launch, output=output, paused=paused)


def pin_directories(paths: Sequence[Path]) -> dict[Path, tuple[int, int]]:
    """Record the identity of each directory so Landlock can refuse a later replacement."""
    pins: dict[Path, tuple[int, int]] = {}
    for path in paths:
        try:
            found = os.lstat(path)
            os.close(_landlock_exec.open_pinned_directory(path, found.st_dev, found.st_ino))
        except OSError as error:
            raise SandboxError(f"cannot pin sandbox path {path}: {error}") from error
        pins[path] = (found.st_dev, found.st_ino)
    return pins


def confined_argv(
    argv: Sequence[str],
    policy: SandboxPolicy,
    *,
    backend: SandboxBackend | None = None,
) -> list[str]:
    """Return argv that starts `argv` already wrapped in the host write sandbox."""
    return wrap_command(argv, policy, backend=backend)

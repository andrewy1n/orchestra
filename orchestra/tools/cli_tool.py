from __future__ import annotations

import fcntl
import io
import json
import os
import signal
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO, ClassVar, Literal, Protocol, TypeAlias, overload

from orchestra.tools.errors import ToolError, ToolNotFoundError, ToolTimeoutError, ToolVersionError
from orchestra.tools.version import Version
from orchestra.tools.version import parse_version as _parse_version

JsonValue: TypeAlias = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]

OWNER_ENV = "ORCHESTRA_PROCESS_OWNER"


@dataclass(frozen=True)
class ProcessIdentity:
    """Stable identity for a process this runtime started."""

    pid: int
    start_time: int
    marker: str
    pgid: int


class RunFn(Protocol):
    @overload
    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        input: str | None,
        timeout: float | None,
        capture_output: bool,
        text: Literal[True],
        check: bool,
        env: Mapping[str, str] | None,
    ) -> subprocess.CompletedProcess[str]: ...

    @overload
    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        input: bytes | None,
        timeout: float | None,
        capture_output: bool,
        text: Literal[False],
        check: bool,
        env: Mapping[str, str] | None,
    ) -> subprocess.CompletedProcess[bytes]: ...


class ProcessLock:
    """A process-scoped advisory lock on a stable directory inode."""

    def __init__(self, descriptor: int) -> None:
        self._descriptor = descriptor

    @classmethod
    @contextmanager
    def open(cls, directory: Path) -> Generator[ProcessLock]:
        directory.mkdir(exist_ok=True)
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            yield cls(descriptor)
        finally:
            os.close(descriptor)

    def acquire(self, *, blocking: bool = True, shared: bool = False) -> bool:
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        try:
            fcntl.flock(self._descriptor, mode | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            if blocking:
                raise
            return False
        return True


def _process_stat(pid: int) -> tuple[str, int] | None:
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    # nosemgrep: orchestra.fail-loud-except -- no /proc entry means no process to describe
    except OSError:
        return None
    close = text.rfind(")")
    if close < 0:
        return None
    fields = text[close + 2 :].split()
    if len(fields) < 20:
        return None
    try:
        return fields[0], int(fields[19])
    # nosemgrep: orchestra.fail-loud-except -- an unparsable stat line identifies no process
    except ValueError:
        return None


def process_start_time(pid: int) -> int | None:
    """Return the kernel start time for `pid`, or None when the process is gone."""
    found = _process_stat(pid)
    return None if found is None else found[1]


def process_alive(pid: int) -> bool:
    found = _process_stat(pid)
    return found is not None and found[0] != "Z"


def process_group_id(pid: int) -> int | None:
    try:
        return os.getpgid(pid)
    # nosemgrep: orchestra.fail-loud-except -- a process that cannot be inspected has no group to report
    except OSError:
        return None


def process_marker(pid: int) -> str | None:
    try:
        environ = Path(f"/proc/{pid}/environ").read_bytes()
    # nosemgrep: orchestra.fail-loud-except -- an unreadable environ carries no owner marker
    except OSError:
        return None
    prefix = f"{OWNER_ENV}=".encode()
    for entry in environ.split(b"\0"):
        if entry.startswith(prefix):
            return entry[len(prefix) :].decode("utf-8", errors="replace")
    return None


def identify_process(pid: int, marker: str) -> ProcessIdentity | None:
    if not process_alive(pid):
        return None
    start_time = process_start_time(pid)
    pgid = process_group_id(pid)
    found = process_marker(pid)
    if start_time is None or pgid is None or found != marker:
        return None
    return ProcessIdentity(pid, start_time, marker, pgid)


def identity_matches(identity: ProcessIdentity) -> bool:
    return identify_process(identity.pid, identity.marker) == identity


def process_parent(pid: int) -> tuple[int, int] | None:
    """Return the parent pid and start time of a live process."""
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    # nosemgrep: orchestra.fail-loud-except -- no /proc entry means no live process
    except OSError:
        return None
    close = text.rfind(")")
    if close < 0:
        return None
    fields = text[close + 2 :].split()
    if len(fields) < 20 or fields[0] == "Z":
        return None
    try:
        return int(fields[1]), int(fields[19])
    # nosemgrep: orchestra.fail-loud-except -- an unparsable stat line identifies no process
    except ValueError:
        return None


def descends_from(pid: int, root: int, root_start: int) -> bool:
    """Report whether `pid` is the live process `root` or one of its descendants."""
    chain: list[tuple[int, int, int]] = []
    current = pid
    while current > 0:
        found = process_parent(current)
        if found is None:
            return False
        parent, start = found
        chain.append((current, parent, start))
        if current == root:
            if start != root_start:
                return False
            return all(process_parent(member) == (above, began) for member, above, began in chain)
        current = parent
    return False


def process_ownership_supported() -> bool:
    """Report whether this host exposes the `/proc` data that process ownership reads."""
    if os.name != "posix" or _process_stat(os.getpid()) is None:
        return False
    try:
        Path("/proc/self/environ").read_bytes()
    # nosemgrep: orchestra.fail-loud-except -- an unreadable environ means ownership is unsupported
    except OSError:
        return False
    return True


def owned_processes(marker: str) -> tuple[ProcessIdentity, ...]:
    """Return live processes whose owner marker is `marker` or one of its `marker:` children."""
    if not marker:
        return ()
    child_prefix = f"{marker}:"
    current = os.getpid()
    found: list[ProcessIdentity] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == current:
            continue
        owner = process_marker(pid)
        if owner is None or (owner != marker and not owner.startswith(child_prefix)):
            continue
        identity = identify_process(pid, owner)
        if identity is not None:
            found.append(identity)
    return tuple(found)


def try_signal_owned_process(identity: ProcessIdentity, signum: int) -> str | None:
    """Signal one process only after its identity matches."""
    if not identity_matches(identity):
        if not process_alive(identity.pid) or process_start_time(identity.pid) != (
            identity.start_time
        ):
            return None
        return f"refusing to signal pid {identity.pid} without a matching owner identity"
    try:
        os.kill(identity.pid, signum)
    # nosemgrep: orchestra.fail-loud-except -- the process already exited, which is the goal
    except ProcessLookupError:
        return None
    except OSError as error:
        return f"cannot signal process: {error}"
    return None


def signal_owned_group(identity: ProcessIdentity, signum: int) -> None:
    """Signal a process group only after identity matches. Never signal on PID alone."""
    if os.name != "posix":
        raise ToolError("process-group signals require a Unix host", [], None, "")
    if not identity_matches(identity):
        if not process_alive(identity.pid):
            _reap(identity.pid)
            return
        raise ToolError(
            f"refusing to signal pid {identity.pid} without a matching owner identity",
            [],
            None,
            "",
        )
    try:
        os.killpg(identity.pgid, signum)
    # nosemgrep: orchestra.fail-loud-except -- the group already exited, which is the goal
    except ProcessLookupError:
        return
    except OSError as error:
        raise ToolError(f"cannot signal process group: {error}", [], None, "") from error


def try_signal_owned_group(identity: ProcessIdentity, signum: int) -> str | None:
    """Signal an owned group, or return why the signal was refused."""
    if os.name != "posix":
        return "process-group signals require a Unix host"
    if not identity_matches(identity):
        if not process_alive(identity.pid):
            _reap(identity.pid)
            return None
        return f"refusing to signal pid {identity.pid} without a matching owner identity"
    try:
        os.killpg(identity.pgid, signum)
    # nosemgrep: orchestra.fail-loud-except -- the group already exited, which is the goal
    except ProcessLookupError:
        return None
    except OSError as error:
        return f"cannot signal process group: {error}"
    return None


def loopback_tcp_ready(port: int, timeout: float = 0.2) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        return sock.connect_ex(("127.0.0.1", port)) == 0
    # nosemgrep: orchestra.fail-loud-except -- a readiness probe: a socket error means not ready
    except OSError:
        return False
    finally:
        sock.close()


def loopback_http_ready(port: int, path: str, timeout: float = 0.3) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        if sock.connect_ex(("127.0.0.1", port)) != 0:
            return False
        request = f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"
        sock.sendall(request.encode("ascii"))
        data = sock.recv(64)
    # nosemgrep: orchestra.fail-loud-except -- a readiness probe: a socket error means not ready
    except OSError:
        return False
    finally:
        sock.close()
    line = data.split(b"\r\n", 1)[0].decode("ascii", errors="replace")
    parts = line.split()
    if len(parts) < 2 or not parts[1].isdigit():
        return False
    status = int(parts[1])
    return 200 <= status < 300


def reap_process(pid: int) -> None:
    _reap(pid)


def _reap(pid: int) -> None:
    try:
        os.waitpid(pid, os.WNOHANG)
    # nosemgrep: orchestra.fail-loud-except -- no child to reap
    except ChildProcessError:
        return
    # nosemgrep: orchestra.fail-loud-except -- reaping is best effort; the process already exited
    except OSError:
        return


class ProcessHandle:
    def __init__(
        self,
        process: subprocess.Popen[bytes],
        marker: str | None = None,
        *,
        tree_marker: str | None = None,
    ) -> None:
        self._process: subprocess.Popen[bytes] = process
        self._marker = marker
        self._tree_marker = tree_marker

    @property
    def pid(self) -> int:
        return self._process.pid

    @property
    def identity(self) -> ProcessIdentity | None:
        if self._marker is None:
            return None
        return identify_process(self._process.pid, self._marker)

    def verified_identity(self, timeout: float) -> ProcessIdentity | None:
        """Wait for the launched process to expose its owner identity.

        The kernel can publish `/proc/<pid>/environ` after `Popen` returns.
        """
        if self._marker is None:
            return None
        deadline = time.monotonic() + timeout
        while True:
            identity = self.identity
            if identity is not None:
                return identity
            if self.returncode is not None or time.monotonic() >= deadline:
                return None
            time.sleep(0.01)

    @staticmethod
    def pid_exists(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        # nosemgrep: orchestra.fail-loud-except -- ESRCH is the answer: the process is gone
        except ProcessLookupError:
            return False
        return True

    @property
    def returncode(self) -> int | None:
        return self._process.poll()

    @property
    def group_exists(self) -> bool:
        if os.name != "posix":
            raise ToolError("process-group inspection requires a Unix host", [], None, "")
        try:
            os.killpg(self._process.pid, 0)
        # nosemgrep: orchestra.fail-loud-except -- ESRCH is the answer: the group is gone
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError as error:
            raise ToolError(f"cannot inspect process group: {error}", [], None, "") from error
        return True

    def wait(self, timeout: float | None = None) -> int:
        try:
            return self._process.wait(timeout=timeout)
        except subprocess.TimeoutExpired as error:
            raise ToolTimeoutError(
                f"process timed out after {timeout}s", [str(self._process.args)], None, ""
            ) from error

    def terminate_group(self) -> None:
        self._signal_group(signal.SIGTERM)

    def kill_group(self) -> None:
        self._signal_group(signal.SIGKILL)

    def kill_tree(self) -> None:
        """Kill every process the command started, including those in their own sessions."""
        if self._tree_marker is None:
            raise ToolError("process was not started with mark_tree", [], None, "")
        root = self.pid if self.returncode is None else None
        _stop_tree(root, self._tree_marker, Path("/"), isolated=True)

    def _signal_group(self, signum: int) -> None:
        if os.name != "posix":
            raise ToolError("process-group signals require a Unix host", [], None, "")
        try:
            os.killpg(self._process.pid, signum)
        # nosemgrep: orchestra.fail-loud-except -- the group already exited, which is the goal
        except ProcessLookupError:
            return
        except OSError as error:
            raise ToolError(f"cannot signal process group: {error}", [], None, "") from error


RunTimeout = subprocess.TimeoutExpired

_TREE_READS = 8
_TREE_MARKER = "ORCHESTRA_PROCESS_TREE"
_TABLE_TIMEOUT_S = 10.0
_PAUSE_POLL_S = 0.2


@dataclass(frozen=True)
class _ProcessRow:
    parent: int
    marked: bool


def _tree(rows: Mapping[int, _ProcessRow], root: int | None) -> set[int]:
    children: dict[int, list[int]] = {}
    for pid, row in rows.items():
        children.setdefault(row.parent, []).append(pid)
    found = {pid for pid, row in rows.items() if row.marked}
    if root is not None:
        found.add(root)
    pending = list(found)
    while pending:
        for child in children.get(pending.pop(), ()):
            if child not in found:
                found.add(child)
                pending.append(child)
    return found


def _send(pid: int, signum: int) -> None:
    # nosemgrep: orchestra.fail-loud-suppress -- the process is gone or is no longer ours
    with suppress(ProcessLookupError, PermissionError):
        os.kill(pid, signum)


@overload
def run_subprocess(
    argv: Sequence[str],
    *,
    cwd: Path,
    input: str | None,
    timeout: float | None,
    capture_output: bool,
    text: Literal[True],
    check: bool,
    env: Mapping[str, str] | None,
) -> subprocess.CompletedProcess[str]: ...


@overload
def run_subprocess(
    argv: Sequence[str],
    *,
    cwd: Path,
    input: bytes | None,
    timeout: float | None,
    capture_output: bool,
    text: Literal[False],
    check: bool,
    env: Mapping[str, str] | None,
) -> subprocess.CompletedProcess[bytes]: ...


def run_subprocess(
    argv: Sequence[str],
    *,
    cwd: Path,
    input: str | bytes | None,
    timeout: float | None,
    capture_output: bool,
    text: bool,
    check: bool,
    env: Mapping[str, str] | None,
) -> subprocess.CompletedProcess[str] | subprocess.CompletedProcess[bytes]:
    if text:
        assert input is None or isinstance(input, str)
        return subprocess.run(
            list(argv),
            cwd=cwd,
            input=input,
            timeout=timeout,
            capture_output=capture_output,
            text=True,
            check=check,
            env=env,
            errors="replace",
        )
    assert input is None or isinstance(input, bytes)
    return subprocess.run(
        list(argv),
        cwd=cwd,
        input=input,
        timeout=timeout,
        capture_output=capture_output,
        text=False,
        check=check,
        env=env,
    )


def _exit_error(argv: Sequence[str], returncode: int, stderr: str) -> ToolError:
    message = f"{argv[0]} exited with code {returncode}"
    detail = stderr.strip()
    if detail:
        message = f"{message}: {detail}"
    return ToolError(message, argv, returncode, stderr)


@dataclass(frozen=True)
class Attempt:
    """How one run ended; `returncode` is None when the program did not start or finish."""

    returncode: int | None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    waited: float = 0.0


def _decoded(output: object) -> str:
    if isinstance(output, bytes):
        return output.decode("utf-8", errors="replace")
    return output if isinstance(output, str) else ""


def _pump(pipe: IO[bytes], chunks: list[bytes], sink: io.FileIO) -> None:
    while chunk := os.read(pipe.fileno(), 65536):
        chunks.append(chunk)
        sink.write(chunk)


def _text_of(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def read_json(text: str) -> JsonValue:
    """Return None for text that is not JSON."""
    try:
        return json.loads(text)
    # nosemgrep: orchestra.fail-loud-except -- read_json returns None for text that is not JSON
    except json.JSONDecodeError:
        return None


class LaunchHook(Protocol):
    def launching(self) -> AbstractContextManager[Callable[[int], None]]: ...

    def finished(self) -> None: ...


class CliTool:
    executable: ClassVar[str]
    min_version: ClassVar[Version] = Version(0, 0)

    def __init__(
        self,
        cwd: Path,
        *,
        run: RunFn = run_subprocess,
        timeout: float | None = 30.0,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self._cwd: Path = cwd
        self._run: RunFn = run
        self._timeout: float | None = timeout
        self._env: Mapping[str, str] | None = env
        self._version: Version | None = None

    @classmethod
    def parse_version(cls, output: str) -> Version:
        return _parse_version(output)

    @property
    def version(self) -> Version:
        if self._version is None:
            result = self._execute(["--version"], None)
            try:
                found = self.parse_version(result.stdout)
            except ValueError as error:
                raise ToolError(
                    f"cannot parse {self.executable} version: {error}",
                    [self.executable, "--version"],
                    result.returncode,
                    result.stderr,
                ) from error
            if found < self.min_version:
                raise ToolVersionError(
                    f"{self.executable} version {found} is below required {self.min_version}",
                    [self.executable, "--version"],
                    result.returncode,
                    result.stderr,
                )
            self._version = found
        return self._version

    def _check_version(self) -> None:
        _ = self.version

    def require(self, version: Version, feature: str) -> None:
        found = self.version
        if found < version:
            raise ToolVersionError(
                f"{feature} needs {self.executable} {version} or newer, found {found}",
                [self.executable],
                None,
                "",
            )

    def _execute(self, args: Sequence[str], input: str | None) -> subprocess.CompletedProcess[str]:
        argv = [self.executable, *args]
        try:
            result = self._run(
                argv,
                cwd=self._cwd,
                input=input,
                timeout=self._timeout,
                capture_output=True,
                text=True,
                check=False,
                env=self._env,
            )
        except OSError as error:
            raise ToolNotFoundError(f"cannot run {argv[0]}: {error}", argv, None, "") from error
        except subprocess.TimeoutExpired as error:
            raise ToolTimeoutError(
                f"{argv[0]} timed out after {self._timeout}s", argv, None, ""
            ) from error
        if result.returncode != 0:
            raise _exit_error(argv, result.returncode, result.stderr)
        return result

    def attempt(self, args: Sequence[str], input: str | None) -> Attempt:
        """Run once and report every outcome, with the output of a failed or stopped run."""
        argv = [self.executable, *args]
        try:
            done = self._run(
                argv,
                cwd=self._cwd,
                input=input,
                timeout=self._timeout,
                capture_output=True,
                text=True,
                check=False,
                env=self._env,
            )
        except OSError as error:
            return Attempt(None, stderr=f"cannot run {argv[0]}: {error}")
        except subprocess.TimeoutExpired as error:
            return Attempt(None, _decoded(error.stdout), _decoded(error.stderr), timed_out=True)
        return Attempt(done.returncode, done.stdout, done.stderr)

    _share_process_group = False

    @staticmethod
    def share_process_group() -> None:
        """Keep command trees in the current detached worker's process group."""
        CliTool._share_process_group = True

    def attempt_tree(
        self,
        args: Sequence[str],
        input: str | None,
        launch: LaunchHook | None = None,
        *,
        output: Path | None = None,
        paused: Callable[[], bool] | None = None,
    ) -> Attempt:
        """Run once and stop the command tree at its time limit.

        `output` receives standard output while the command runs. Time during which `paused`
        holds moves the limit, by at most one extra limit.
        """
        isolated = not CliTool._share_process_group
        argv = [self.executable, *args]
        marker = uuid.uuid4().hex
        env = {**(os.environ if self._env is None else self._env), _TREE_MARKER: marker}
        binding = launch.launching() if launch is not None else nullcontext(None)
        with ExitStack() as files:
            stdin: int | IO[str] | None = None
            if input is not None:
                stdin = subprocess.PIPE
                if paused is not None:
                    # Python before 3.13 drops unsent input when `communicate` is retried.
                    stdin = files.enter_context(
                        tempfile.TemporaryFile(
                            "w+", encoding=io.text_encoding(None), errors="replace"
                        )
                    )
                    stdin.write(input)
                    stdin.seek(0)
                    input = None
            sink: IO[bytes] | None = None
            if output is not None:
                output.write_bytes(b"")
                sink = files.enter_context(output.open("ab"))
            try:
                with binding as bind:
                    process = subprocess.Popen(
                        argv,
                        cwd=self._cwd,
                        env=env,
                        stdin=stdin,
                        stdout=subprocess.PIPE if sink is None else sink,
                        stderr=subprocess.PIPE,
                        text=True,
                        errors="replace",
                        start_new_session=isolated,
                    )
                    if bind is not None:
                        bind(process.pid)
            except OSError as error:
                if output is not None:
                    output.unlink(missing_ok=True)
                return Attempt(None, stderr=f"cannot run {argv[0]}: {error}")
            with process:
                try:
                    stdout, stderr, waited, expired = self._communicate(process, input, paused)
                    if expired is not None:
                        _stop_tree(process.pid, marker, self._cwd, isolated=isolated)
                        return Attempt(
                            None,
                            _decoded(expired.stdout if output is None else output.read_bytes()),
                            _decoded(expired.stderr),
                            timed_out=True,
                            waited=waited,
                        )
                except BaseException:
                    _stop_tree(process.pid, marker, self._cwd, isolated=isolated)
                    raise
                finally:
                    if launch is not None:
                        launch.finished()
        if output is not None:
            stdout = output.read_text(errors="replace")
        return Attempt(process.returncode, stdout, stderr, waited=waited)

    def _communicate(
        self,
        process: subprocess.Popen[str],
        input: str | None,
        paused: Callable[[], bool] | None,
    ) -> tuple[str, str, float, subprocess.TimeoutExpired | None]:
        """Return the output, the credited pause, and the expiry when the limit passed."""
        limit = self._timeout
        step = limit if paused is None or limit is None else _PAUSE_POLL_S
        sampled = time.monotonic()
        deadline = None if limit is None else sampled + limit
        waited = 0.0
        while True:
            try:
                stdout, stderr = process.communicate(input, timeout=step)
                return stdout, stderr, waited, None
            except subprocess.TimeoutExpired as error:
                now = time.monotonic()
                if paused is None or limit is None or deadline is None:
                    return "", "", waited, error
                if paused():
                    credit = min(now - sampled, limit - waited)
                    waited += credit
                    deadline += credit
                sampled = now
                if now >= deadline:
                    return "", "", waited, error

    def _execute_bytes(
        self, args: Sequence[str], input: bytes | None
    ) -> subprocess.CompletedProcess[bytes]:
        argv = [self.executable, *args]
        try:
            result = self._run(
                argv,
                cwd=self._cwd,
                input=input,
                timeout=self._timeout,
                capture_output=True,
                text=False,
                check=False,
                env=self._env,
            )
        except OSError as error:
            raise ToolNotFoundError(f"cannot run {argv[0]}: {error}", argv, None, "") from error
        except subprocess.TimeoutExpired as error:
            raise ToolTimeoutError(
                f"{argv[0]} timed out after {self._timeout}s", argv, None, ""
            ) from error
        if result.returncode != 0:
            stderr = result.stderr.decode("utf-8", errors="replace")
            raise _exit_error(argv, result.returncode, stderr)
        return result

    def capture_group(
        self, argv: Sequence[str], *, mirror: Path | None = None
    ) -> subprocess.CompletedProcess[str]:
        """Capture a command, stopping its process group on timeout or cancellation.

        `mirror` names a file that receives the output while the command runs.
        """
        if mirror is not None:
            return self._capture_mirrored(argv, mirror)
        process = None
        try:
            process = subprocess.Popen(
                list(argv),
                cwd=self._cwd,
                env=self._env,
                start_new_session=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
            )
            stdout, stderr = process.communicate(timeout=self._timeout)
            return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)
        except BaseException:
            if process is not None:
                # nosemgrep: orchestra.fail-loud-suppress -- the group already exited; the first error is raised
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
            raise
        finally:
            if process is not None:
                # Popen's context exit waits for the process to finish.
                with process:
                    pass

    def _capture_mirrored(
        self, argv: Sequence[str], mirror: Path
    ) -> subprocess.CompletedProcess[str]:
        deadline = None if self._timeout is None else time.monotonic() + self._timeout

        def left() -> float | None:
            return None if deadline is None else max(0.0, deadline - time.monotonic())

        outputs: tuple[list[bytes], list[bytes]] = ([], [])
        with (
            mirror.open("ab", buffering=0) as sink,
            subprocess.Popen(
                list(argv),
                cwd=self._cwd,
                env=self._env,
                start_new_session=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ) as process,
        ):
            pumps = [
                threading.Thread(target=_pump, args=(pipe, chunks, sink), daemon=True)
                for pipe, chunks in zip((process.stdout, process.stderr), outputs, strict=True)
            ]
            try:
                for pump in pumps:
                    pump.start()
                for pump in pumps:
                    pump.join(left())
                    if pump.is_alive():
                        raise subprocess.TimeoutExpired(list(argv), self._timeout or 0.0)
                process.wait(left())
            except BaseException:
                # nosemgrep: orchestra.fail-loud-suppress -- the group already exited; the first error is raised
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                for pump in pumps:
                    if pump.ident is not None:
                        pump.join(1.0)
                raise
        stdout, stderr = (_text_of(b"".join(chunks)) for chunks in outputs)
        return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)

    def start_process(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        stdin: int | IO[bytes] | None = subprocess.DEVNULL,
        stdout: int | IO[bytes] | None = subprocess.DEVNULL,
        stderr: int | IO[bytes] | None = subprocess.STDOUT,
        pass_fds: Sequence[int] = (),
        owner_marker: str | None = None,
        mark_tree: bool = False,
    ) -> ProcessHandle:
        command = list(argv)
        if os.name != "posix":
            raise ToolError("detached process launch requires a Unix host", command, None, "")
        source = env if env is not None else self._env
        launch_env: Mapping[str, str] | None
        if owner_marker is None:
            launch_env = source
        else:
            launch_env = dict(os.environ if source is None else source)
            launch_env[OWNER_ENV] = owner_marker
        tree_marker = uuid.uuid4().hex if mark_tree else None
        if tree_marker is not None:
            launch_env = {
                **(os.environ if launch_env is None else launch_env),
                _TREE_MARKER: tree_marker,
            }
        try:
            process = subprocess.Popen(
                command,
                cwd=cwd or self._cwd,
                env=launch_env,
                stdin=stdin,
                stdout=stdout,
                stderr=stderr,
                close_fds=True,
                pass_fds=tuple(pass_fds),
                start_new_session=True,
            )
        except OSError as error:
            raise ToolNotFoundError(
                f"cannot start {command[0]}: {error}", command, None, ""
            ) from error
        return ProcessHandle(process, owner_marker, tree_marker=tree_marker)

    def replace_process(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
    ) -> None:
        """Replace this process with `argv`, keeping the current pid and process group."""
        command = list(argv)
        if not command:
            raise ToolError(
                "cannot replace the current process with an empty command",
                command,
                None,
                "",
            )
        source = env if env is not None else self._env
        launch_env = dict(os.environ if source is None else source)
        try:
            os.execvpe(command[0], command, launch_env)
        except OSError as error:
            raise ToolNotFoundError(
                f"cannot start {command[0]}: {error}", command, None, ""
            ) from error

    def _text(self, *args: str, input: str | None = None) -> str:
        self._check_version()
        return self._execute(args, input).stdout.strip()

    def _json(self, *args: str, input: str | None = None) -> JsonValue:
        self._check_version()
        result = self._execute(args, input)
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as error:
            raise ToolError(
                f"{self.executable} produced invalid JSON: {error}",
                [self.executable, *args],
                result.returncode,
                result.stderr,
            ) from error


def _stop_tree(root: int | None, marker: str, cwd: Path, *, isolated: bool) -> None:
    """Kill the marked processes and the tree under `root`, which is None once it is reaped."""
    table = _ProcessTable(cwd, timeout=_TABLE_TIMEOUT_S)
    frozen: set[int] = set()
    try:
        # nosemgrep: orchestra.fail-loud-suppress -- the finally block still kills the frozen and root processes
        with suppress(ToolError):
            for _ in range(_TREE_READS):
                found = _tree(table.rows(marker), root) - frozen
                if not found:
                    break
                for pid in found:
                    _send(pid, signal.SIGSTOP)
                frozen |= found
    finally:
        for pid in frozen:
            _send(pid, signal.SIGKILL)
        if root is not None:
            if isolated:
                # nosemgrep: orchestra.fail-loud-suppress -- the group is gone or is no longer ours
                with suppress(ProcessLookupError, PermissionError):
                    os.killpg(root, signal.SIGKILL)
            else:
                _send(root, signal.SIGKILL)


class _ProcessTable(CliTool):
    executable: ClassVar[str] = "ps"

    def rows(self, marker: str) -> dict[int, _ProcessRow]:
        """Map each process id to its parent and to whether its environment holds the marker."""
        argv = [self.executable, "axeww", "-o", "pid=,ppid=,command="]
        output = self._execute(argv[1:], None).stdout
        entry = f"{_TREE_MARKER}={marker}"
        rows: dict[int, _ProcessRow] = {}
        for line in output.splitlines():
            fields = line.split(maxsplit=2)
            if not fields:
                continue
            try:
                pid, parent = int(fields[0]), int(fields[1])
            except (IndexError, ValueError) as error:
                raise ToolError(f"cannot parse ps output: {line!r}", argv, 0, "") from error
            rows[pid] = _ProcessRow(parent, entry in line)
        return rows

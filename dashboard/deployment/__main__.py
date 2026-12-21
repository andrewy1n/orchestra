"""Manage versioned local dashboard releases and their systemd user service."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar
from urllib.request import urlopen

from orchestra.canon.backend import open_backend
from orchestra.canon.errors import StoreError
from orchestra.canon.project import CANON_STORE_ENV
from orchestra.canon.workspace import ORCHESTRA_STORE_ENV, Access, StoreNotReady, Workspace
from orchestra.tools import CliTool, Git, JsonValue, ToolError, ToolTimeoutError


class DeployError(Exception):
    pass


_FETCH_HEAD_FIX = "Run git switch --detach in the primary checkout before installing --git-fetch."


def _fetch_git_path() -> Path:
    git = shutil.which("git")
    if git is None:
        raise DeployError(f"Put git on PATH. {_FETCH_HEAD_FIX}")
    return Path(git).absolute()


class Command(CliTool):
    def run(self, *args: str) -> str:
        result = self.attempt(args, None)
        if result.returncode != 0:
            detail = "\n".join(
                part.strip() for part in (result.stdout, result.stderr) if part.strip()
            )
            outcome = "timed out" if result.timed_out else f"failed with exit {result.returncode}"
            raise DeployError(f"{self.executable} {' '.join(args)} {outcome}\n{detail}".rstrip())
        return result.stdout.strip()


class Systemctl(Command):
    executable: ClassVar[str] = "systemctl"


class Journalctl(Command):
    executable: ClassVar[str] = "journalctl"


class Npm(Command):
    executable: ClassVar[str] = "npm"


class Uv(Command):
    executable: ClassVar[str] = "uv"


def _write(path: Path, content: str) -> None:
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as file:
        staged = Path(file.name)
        try:
            file.write(content)
            file.close()
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)


def _unit_quote(value: str, *, command: bool = False) -> str:
    literal = value.replace("%", "%%")
    return json.dumps(literal.replace("$", "$$") if command else literal, ensure_ascii=False)


@dataclass(frozen=True)
class Releases:
    current: str = ""
    previous: str = ""


@dataclass(frozen=True)
class Deployment:
    source: Path
    project: Path
    state: Path
    units: Path
    port: int

    @property
    def service(self) -> str:
        return f"orchestra-dashboard-{self.port}.service"

    @property
    def timer(self) -> str:
        return f"orchestra-dashboard-update-{self.port}.timer"

    @property
    def fetch_timer(self) -> str:
        return f"orchestra-dashboard-fetch-{self.port}.timer"

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def live(self) -> Path:
        return self.state / "live"

    def control(self, *args: str) -> str:
        return Systemctl(self.project, timeout=90).run("--user", *args)

    @property
    def updater_unit(self) -> Path:
        return self.units / self.timer.replace(".timer", ".service")

    def install(self, auto_update: bool, *, git_fetch: bool = False) -> None:
        if self.source != self.project:
            raise DeployError(f"Run deploy install from the primary checkout at {self.project}.")
        git_path = _fetch_git_path() if git_fetch else None
        if git_path is not None:
            self.check_fetch_safe(Git(self.project, timeout=120))
        launcher = self.source / "dashboard" / "bin" / "deploy"
        if not launcher.is_file():
            raise DeployError(f"Dashboard deploy launcher is missing: {launcher}")
        target = Workspace.resolve(self.project, access=Access.READ).open()
        if target.project_root != self.project:
            raise DeployError(f"Select a Canon store for the primary checkout at {self.project}.")
        _write(self.state / "project", str(self.project))
        _write(self.state / "store", str(target.store_path))
        self.units.mkdir(parents=True, exist_ok=True)
        python = _unit_quote(str(self.live / "bin" / "python"), command=True)
        store = _unit_quote(f"{CANON_STORE_ENV}={target.store_path}")
        path = _unit_quote(f"PATH={os.environ.get('PATH', os.defpath)}")
        working_directory = str(target.project_root).replace("%", "%%")
        if working_directory != working_directory.rstrip() or "\n" in working_directory:
            raise DeployError(f"Unsupported project path for systemd: {target.project_root!r}")
        _write(
            self.units / self.service,
            f"""[Unit]
Description=Orchestra dashboard on port {self.port}

[Service]
WorkingDirectory={working_directory}
Environment={store}
Environment={path}
UnsetEnvironment={ORCHESTRA_STORE_ENV}
ExecStart={python} -I -m dashboard.backend.server --port {self.port}
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
""",
        )
        if auto_update:
            _write(
                self.updater_unit,
                f"""[Unit]
Description=Update the Orchestra dashboard on port {self.port}

[Service]
Type=oneshot
Environment={path}
Environment=GIT_TERMINAL_PROMPT=0
Environment={_unit_quote(f"XDG_STATE_HOME={self.state.parents[2]}")}
Environment={_unit_quote(f"XDG_CONFIG_HOME={self.units.parents[1]}")}
ExecStart={_unit_quote(str(launcher), command=True)} --port {self.port} update --automatic
""",
            )
            _write(
                self.units / self.timer,
                f"""[Unit]
Description=Check origin/main for dashboard updates on port {self.port}

[Timer]
OnStartupSec=5min
OnUnitInactiveSec=5min

[Install]
WantedBy=timers.target
""",
            )
        if git_path is not None:
            self._write_fetch_units(git_path, working_directory, path)
        self.control("daemon-reload")
        self.update()
        self.control("enable", self.service)
        if auto_update:
            (self.state / "paused").unlink(missing_ok=True)
            self.control("enable", "--now", self.timer)
        if git_path is not None:
            self.control("enable", "--now", self.fetch_timer)

    def check_fetch_safe(self, git: Git) -> None:
        if git.branch_or_none() is not None:
            raise DeployError(_FETCH_HEAD_FIX)
        fetched = f"refs/orchestra/dashboard/{self.port}/fetch-check"
        git.text(
            "fetch",
            "--no-tags",
            "--prune",
            "--no-write-fetch-head",
            "origin",
            f"+refs/heads/main:{fetched}/main",
            f"+refs/heads/phase/*:{fetched}/phase/*",
        )
        remote = git.ref_names(f"{fetched}/")
        problems: list[str] = []
        for ref, sha in sorted(git.ref_names("refs/heads/main", "refs/heads/phase/").items()):
            branch = ref.removeprefix("refs/heads/")
            upstream = remote.get(f"{fetched}/{branch}")
            if upstream is None:
                problems.append(f"{branch} is not on origin")
            elif sha != upstream and not git.is_ancestor(sha, upstream):
                problems.append(f"{branch} has commits that origin does not have")
        for line in git.text("worktree", "list", "--porcelain").splitlines():
            branch = line.removeprefix("branch refs/heads/")
            if line.startswith("branch ") and (branch == "main" or branch.startswith("phase/")):
                problems.append(f"{branch} is checked out in a worktree")
        if problems:
            raise DeployError(
                "--git-fetch overwrites local main and phase/* branches with origin. "
                "Push or delete these branches first: " + "; ".join(problems) + "."
            )

    def _write_fetch_units(self, git_path: Path, working_directory: str, path: str) -> None:
        fetch_command = (
            f"{_unit_quote(str(git_path), command=True)} fetch --no-tags --prune origin "
            "+refs/heads/main:refs/heads/main +refs/heads/phase/*:refs/heads/phase/*"
        )
        _write(
            self.units / self.fetch_timer.replace(".timer", ".service"),
            f"""[Unit]
Description=Fetch Orchestra dashboard refs on port {self.port}

[Service]
Type=oneshot
WorkingDirectory={working_directory}
Environment={path}
Environment=GIT_TERMINAL_PROMPT=0
ExecStart={fetch_command}
""",
        )
        _write(
            self.units / self.fetch_timer,
            f"""[Unit]
Description=Schedule Orchestra dashboard ref fetches on port {self.port}

[Timer]
OnStartupSec=1min
OnUnitInactiveSec=1min

[Install]
WantedBy=timers.target
""",
        )

    def releases(self) -> Releases:
        manifest = self.state / "releases"
        if not manifest.exists():
            return Releases()
        try:
            current, previous = manifest.read_text(encoding="utf-8").splitlines()
        except ValueError as error:
            raise DeployError(
                f"Invalid releases manifest at {manifest}: expected two release lines."
            ) from error
        valid_name = r"(?:[0-9a-f]{40}|[0-9a-f]{64})-[a-zA-Z0-9_]+"
        if not re.fullmatch(valid_name, current) or (
            previous and (previous == current or not re.fullmatch(valid_name, previous))
        ):
            raise DeployError(f"Invalid releases manifest at {manifest}: invalid release name.")
        return Releases(current, previous)

    def update(self, *, automatic: bool = False) -> None:
        if not (self.units / self.service).is_file():
            raise DeployError("Run deploy install first.")
        releases = self.releases()
        self.recover(releases)
        if not releases.current:
            with socket.socket() as listener:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    listener.bind(("127.0.0.1", self.port))
                except OSError as error:
                    raise DeployError(f"{self.url} is unavailable: {error}") from error
        git = Git(self.source, timeout=120)
        ref = f"refs/orchestra/dashboard/{self.port}/main"
        git.text("fetch", "--no-tags", "--no-write-fetch-head", "origin", f"+refs/heads/main:{ref}")
        sha = git.text("rev-parse", "--verify", f"{ref}^{{commit}}")
        if releases.current.startswith(f"{sha}-") and self.ready(releases.current):
            print(f"Already serving {sha} at {self.url}")
            return
        failed = self.state / "failed-commit"
        if automatic and failed.is_file() and failed.read_text(encoding="utf-8").strip() == sha:
            print(f"Skipping failed dashboard commit {sha}. Run deploy update to retry it.")
            return
        try:
            candidate = self.build(git, sha)
            self.probe_candidate(candidate)
            self.activate(candidate, releases)
        except (DeployError, OSError, StoreError, ToolError):
            _write(failed, f"{sha}\n")
            raise
        failed.unlink(missing_ok=True)

    def build(self, git: Git, sha: str) -> str:
        binding = self.state / "store"
        if not binding.is_file():
            raise DeployError(f"Store binding is missing: {binding}. Run deploy install again.")
        store = Path(binding.read_text(encoding="utf-8").strip())
        if not store.is_dir():
            raise DeployError(f"Bound Canon store is missing: {store}. Run deploy install again.")
        backend = open_backend(store, read_only=True)
        extras = ("--extra", "turso") if backend.remote else ()
        releases = self.state / "versions"
        releases.mkdir(exist_ok=True)
        release = Path(tempfile.mkdtemp(prefix=f"{sha}-", dir=releases))
        try:
            with tempfile.TemporaryDirectory(prefix="orchestra-dashboard-") as temporary:
                checkout = Path(temporary) / "source"
                git.add_detached_worktree(checkout, sha)
                try:
                    frontend = checkout / "dashboard" / "frontend"
                    npm = Npm(frontend, timeout=300)
                    npm.run("ci")
                    npm.run("run", "build")
                    marker = frontend / "dist" / "release.json"
                    marker.write_text(
                        json.dumps({"release": release.name, "commit": sha}), encoding="utf-8"
                    )
                    env = {
                        **os.environ,
                        "UV_PROJECT_ENVIRONMENT": str(release),
                    }
                    uv = Uv(checkout, timeout=300, env=env)
                    uv.run(
                        "sync",
                        "--locked",
                        "--no-dev",
                        "--no-install-project",
                        *extras,
                    )
                    out = Path(temporary) / "wheel"
                    uv.run("build", "--wheel", "--out-dir", str(out))
                    wheels = list(out.glob("*.whl"))
                    if len(wheels) != 1:
                        raise DeployError(
                            f"Expected one dashboard wheel in {out}, found {len(wheels)}."
                        )
                    wheel = wheels[0]
                    uv.run(
                        "pip",
                        "install",
                        "--no-deps",
                        "--python",
                        str(release / "bin" / "python"),
                        str(wheel),
                    )
                finally:
                    git.text("worktree", "remove", "--force", str(checkout))
        except (OSError, ValueError, DeployError, ToolError, KeyboardInterrupt):
            shutil.rmtree(release)
            raise
        return release.name

    def set_live(self, release: str) -> None:
        if release:
            with tempfile.TemporaryDirectory(dir=self.state) as temporary:
                link = Path(temporary) / "live"
                link.symlink_to(self.state / "versions" / release)
                link.replace(self.live)
        else:
            self.live.unlink(missing_ok=True)

    def probe_candidate(self, release: str) -> None:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        python = self.state / "versions" / release / "bin" / "python"
        env = dict(os.environ)
        env.pop(ORCHESTRA_STORE_ENV, None)
        env[CANON_STORE_ENV] = (self.state / "store").read_text(encoding="utf-8")
        with tempfile.TemporaryFile() as log:
            process = CliTool(self.project).start_process(
                [str(python), "-I", "-m", "dashboard.backend.server", "--port", str(port)],
                env=env,
                stdout=log,
            )
            try:
                deadline = time.monotonic() + 75
                reason = "the candidate process exited before serving requests"
                while process.returncode is None and time.monotonic() < deadline:
                    reason = self.readiness_error(release, url)
                    if reason is None:
                        return
                    time.sleep(0.5)
                log.seek(0)
                detail = log.read().decode(errors="replace").strip()
                raise DeployError(
                    f"Candidate dashboard failed its readiness check: {reason}\n{detail}".strip()
                )
            finally:
                process.terminate_group()
                try:
                    process.wait(timeout=5)
                except ToolTimeoutError:
                    process.kill_group()
                    process.wait(timeout=5)

    def ready(self, release: str) -> bool:
        return self.readiness_error(release, self.url) is None

    def readiness_error(self, release: str, endpoint: str) -> str | None:
        request = f"{endpoint}/release.json"
        try:
            with urlopen(request, timeout=2) as response:
                metadata: object = json.load(response)
            if metadata != {"release": release, "commit": release.split("-", 1)[0]}:
                return f"{request} did not identify release {release}"
            request = f"{endpoint}/"
            with urlopen(request, timeout=2) as response:
                if b'<div id="app">' not in response.read():
                    return f"{request} did not serve the dashboard frontend"
            request = f"{endpoint}/api/hub"
            with urlopen(request, timeout=60) as response:
                hub: JsonValue = json.load(response)
        except (OSError, ValueError) as error:
            return f"{request}: {error}"
        if not isinstance(hub, dict) or not isinstance(hub.get("active_phases"), list):
            return f"{request} did not return Work data"
        return None

    def restart(self, release: str) -> None:
        self.set_live(release)
        if not release:
            self.control("stop", self.service)
            return
        self.control("restart", self.service)
        deadline = time.monotonic() + 75
        reason = "the service did not respond"
        while time.monotonic() < deadline:
            reason = self.readiness_error(release, self.url)
            if reason is None:
                return
            time.sleep(0.5)
        journal = Journalctl(self.project, timeout=5).attempt(
            ("--user", "-u", self.service, "-n", "10", "--no-pager"), None
        )
        detail = (journal.stdout if journal.returncode == 0 else journal.stderr).strip()
        raise DeployError(f"Dashboard readiness check failed: {reason}\n{detail}".strip())

    def recover(self, releases: Releases) -> None:
        linked = Path(os.readlink(self.live)).name if self.live.is_symlink() else ""
        if linked != releases.current:
            self.restart(releases.current)
        directory = self.state / "versions"
        if directory.is_dir():
            for release in directory.iterdir():
                if release.name not in (releases.current, releases.previous):
                    shutil.rmtree(release)

    def activate(self, candidate: str, releases: Releases) -> None:
        try:
            self.restart(candidate)
            _write(self.state / "releases", f"{candidate}\n{releases.current}\n")
        except (DeployError, OSError, KeyboardInterrupt) as error:
            try:
                self.restart(releases.current)
            except (DeployError, OSError) as recovery:
                raise DeployError(
                    f"Activation failed: {error}. Recovery also failed: {recovery}"
                ) from recovery
            raise DeployError(
                f"Activation failed: {error}. Restored {releases.current or 'the stopped service'}."
            ) from error
        self.recover(Releases(candidate, releases.current))
        print(f"Serving {candidate.split('-', 1)[0]} at {self.url}")

    def rollback(self) -> None:
        releases = self.releases()
        if not releases.previous:
            raise DeployError("No previous dashboard release is available.")
        _write(self.state / "paused", "Automatic updates paused after rollback.\n")
        self.recover(releases)
        self.activate(releases.previous, releases)

    def updater_problem(self) -> str | None:
        if not self.updater_unit.is_file():
            if (self.units / self.timer).is_file():
                return f"Automatic updater unit is missing: {self.updater_unit}"
            return None
        for line in self.updater_unit.read_text(encoding="utf-8").splitlines():
            if line.startswith("ExecStart="):
                try:
                    command: object = json.JSONDecoder().raw_decode(
                        line.removeprefix("ExecStart=")
                    )[0]
                except ValueError:
                    break
                if not isinstance(command, str):
                    break
                launcher = Path(command.replace("%%", "%").replace("$$", "$"))
                if not launcher.is_file():
                    return f"Automatic updater script is missing: {launcher}"
                return None
        return f"Cannot read automatic updater script path from {self.updater_unit}"

    def status(self) -> None:
        releases = self.releases()
        commit = releases.current.split("-", 1)[0]
        online = bool(releases.current and self.ready(releases.current))
        print(f"URL: {self.url}\nProject: {self.project}")
        print(f"Serving: {commit if online else 'unavailable'}")
        print(f"Last verified: {commit or 'no deployment'}")
        if (self.units / self.fetch_timer).is_file():
            print(f"Git fetch: {self.fetch_timer} installed")
        if (self.state / "paused").exists():
            print("Automatic updates paused. Run install --auto-update to resume.")
        problem = self.updater_problem()
        if problem is not None:
            print(problem)
        failed = self.state / "failed-commit"
        if failed.is_file():
            print(f"Last failed commit: {failed.read_text(encoding='utf-8').strip()}")
        last = self.state / "last-update"
        if last.exists():
            print(f"Last operation: {last.read_text(encoding='utf-8').strip()}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    commands = parser.add_subparsers(dest="command", required=True)
    install = commands.add_parser("install")
    install.add_argument("--auto-update", action="store_true")
    install.add_argument("--git-fetch", action="store_true")
    commands.add_parser("update").add_argument(
        "--automatic", action="store_true", help=argparse.SUPPRESS
    )
    commands.add_parser("status")
    commands.add_parser("rollback")
    args = parser.parse_args()
    port: int = args.port
    if not 1 <= port <= 65535:
        parser.error("--port must be between 1 and 65535")
    source = Path(__file__).resolve().parents[2]
    try:
        if args.command == "install" and args.git_fetch:
            _fetch_git_path()
        project = Git(source).primary_checkout()
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state").resolve()
        config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config").resolve()
        deployment = Deployment(
            source,
            project,
            state / "orchestra" / "dashboard" / str(port),
            config / "systemd" / "user",
            port,
        )
        deployment.state.mkdir(parents=True, exist_ok=True)
        with (deployment.state / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            binding = deployment.state / "project"
            if binding.exists() and binding.read_text(encoding="utf-8") != str(project):
                raise DeployError(f"Port {port} is registered to a different project.")
            if args.command == "status":
                deployment.status()
                return 0
            if (
                args.command == "update"
                and args.automatic
                and (deployment.state / "paused").exists()
            ):
                return 0
            last = deployment.state / "last-update"
            try:
                if args.command == "install":
                    deployment.install(args.auto_update, git_fetch=args.git_fetch)
                elif args.command == "update":
                    deployment.update(automatic=args.automatic)
                else:
                    deployment.rollback()
            except (
                DeployError,
                OSError,
                StoreNotReady,
                StoreError,
                ToolError,
                ValueError,
            ) as error:
                _write(last, f"{args.command} failed: {error}\n")
                raise
            _write(last, f"{args.command} succeeded\n")
    except (DeployError, OSError, StoreNotReady, StoreError, ToolError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

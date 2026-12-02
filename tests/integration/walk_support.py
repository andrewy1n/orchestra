from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from conftest import CANON_CMD, SCHEMAS

from orchestra.conductor.briefs.producers import (
    CANON_WRITE_VERBS,
    BriefCommand,
    brief_commands,
    command_producers,
    command_words,
    extract_commands,
)

WORD = re.compile(r"[a-z][a-z-]*")
SKILLS = Path(__file__).parents[2] / "skills"
SKILL_STEPS = frozenset({"init", "run"})

GITIGNORE = """.write.lock
/.canon/log/
/.canon/records/
/.canon/history/
.worktrees/
.suite/
"""

PULL_REQUEST_URL = "https://github.com/o/r/pull/7"
ORCHESTRA_CMD = [
    sys.executable,
    "-c",
    "import sys; from orchestra.cli import main; sys.exit(main())",
]

POLICY = """[verify.stages]
task = ["unit"]
phase = ["unit"]

[verify.unit]
runner = ["uv", "run", "pytest", "{tests}", "--junitxml={report}"]

[land]
adapter = "github-pr"
merge = "human"

[suite]
mode = "smoke"
command = "true"
gate = "required"

[checks.review]
kind = "review"
plugin = "review"
gate = "block"

[levels.phase]
trigger = "phase-verify"
budget = 60
checks = ["review"]
"""

FAKE_GH = f"""#!/bin/sh
head=$(git ls-remote --heads origin 'phase/*' | cut -f1 | head -n1)
[ -n "$head" ] || head=$(git rev-parse HEAD)
case "$*" in
  "--version") echo "gh version 2.60.0" ;;
  "pr list --head "*" --state open --json number,url") echo "[]" ;;
  "pr create "*) cat >/dev/null; echo "{PULL_REQUEST_URL}" ;;
  "pr view {PULL_REQUEST_URL} --json number,url")
    echo '{json.dumps({"number": 7, "url": PULL_REQUEST_URL})}' ;;
  "pr view 7 --json headRefOid") printf '{{"headRefOid": "%s"}}\\n' "$head" ;;
  "pr checks 7 --json name,state,bucket")
    echo '{json.dumps([{"name": "CI", "state": "SUCCESS", "bucket": "pass"}])}' ;;
  "pr view 7 --json state,headRefOid")
    printf '{{"state": "MERGED", "headRefOid": "%s"}}\\n' "$head" ;;
  *) echo "unexpected gh call: $*" >&2; exit 1 ;;
esac
"""


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True)


class UnnamedCommand(AssertionError):
    pass


def _type(argv: tuple[str, ...]) -> str | None:
    for index, token in enumerate(argv):
        if token == "--type" and index + 1 < len(argv):
            return argv[index + 1]
    return None


def step_commands(step: str) -> tuple[BriefCommand, ...]:
    if step in SKILL_STEPS:
        text = (SKILLS / step / "SKILL.md").read_text(encoding="utf-8")
        return extract_commands(text, step).commands
    return brief_commands(step)


def named_by_brief(step: str, argv: tuple[str, ...]) -> bool:
    words = command_words(argv)
    for command in step_commands(step):
        named = command.argv
        path = command_words(named)
        if named[0] != argv[0] or not path or words[: len(path)] != path:
            continue
        after = named[1 + len(path) :]
        positionals = next(
            (i for i, token in enumerate(after) if token.startswith("-")), len(after)
        )
        if len(words) - len(path) > positionals:
            continue
        named_type = _type(named)
        if argv[0] == "canon" and words[0] in CANON_WRITE_VERBS:
            if named_type == _type(argv):
                return True
        elif named_type in (None, _type(argv)):
            return True
    return False


@dataclass
class World:
    root: Path
    repo: Path
    store: Path
    shim_dir: Path
    home: Path
    step: str | None = None

    @property
    def env(self) -> dict[str, str]:
        env = dict(os.environ)
        env["HOME"] = str(self.home)
        env["PATH"] = f"{self.shim_dir}{os.pathsep}{env.get('PATH', '')}"
        for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_HOST"):
            env.pop(name, None)
        return env

    def run(self, *argv: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        if (
            self.step is not None
            and argv[0] in ("orchestra", "canon")
            and not named_by_brief(self.step, argv)
        ):
            raise UnnamedCommand(f"{self.step} brief names no `{' '.join(argv)}`")
        return self._execute(*argv, cwd=cwd)

    def read(self, *argv: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        if argv[0] in ("orchestra", "canon") and command_producers(argv):
            raise UnnamedCommand(f"`{' '.join(argv)}` writes records and is not a read")
        return self._execute(*argv, cwd=cwd)

    def _execute(self, *argv: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        command = {"orchestra": ORCHESTRA_CMD, "canon": CANON_CMD}.get(argv[0])
        full = [*command, *argv[1:]] if command else list(argv)
        return subprocess.run(
            full, cwd=cwd or self.repo, env=self.env, capture_output=True, text=True, check=False
        )

    def next_step(self, run: str) -> dict[str, object]:
        result = self.read(
            "orchestra", "workflow", "next", run, "--json", "--store", str(self.store)
        )
        assert result.returncode == 0, result.stdout + result.stderr
        step: dict[str, object] = json.loads(result.stdout)
        return step

    def commit_in(self, worktree: Path, message: str = "agent work") -> str:
        _git(worktree, "add", "-A")
        _git(worktree, "commit", "-qm", message, "--allow-empty")
        head = subprocess.run(
            ["git", "-C", str(worktree), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        )
        return head.stdout.strip()

    def shimmed(self) -> list[str]:
        return sorted(path.name for path in self.shim_dir.iterdir())


def build_world(root: Path) -> World:
    shim_dir = root / "bin"
    shim_dir.mkdir()
    gh = shim_dir / "gh"
    gh.write_text(FAKE_GH, encoding="utf-8")
    gh.chmod(0o755)
    home = root / "home"
    home.mkdir()
    repo = root / "repo"
    repo.mkdir()
    origin = root / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    _git(repo, "config", "user.email", "walk@example.com")
    _git(repo, "config", "user.name", "walk")
    _git(repo, "remote", "add", "origin", str(origin))
    world = World(root=root, repo=repo, store=repo, shim_dir=shim_dir, home=home)
    (repo / "orchestra.toml").write_text(POLICY, encoding="utf-8")
    (repo / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
    init = world.run("canon", "--root", str(repo), "init", "--schemas", SCHEMAS)
    assert init.returncode == 0, init.stdout + init.stderr
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    return world

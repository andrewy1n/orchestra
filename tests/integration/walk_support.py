from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from conftest import CANON_CMD, SCHEMAS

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


@dataclass
class World:
    root: Path
    repo: Path
    store: Path
    shim_dir: Path
    home: Path

    @property
    def env(self) -> dict[str, str]:
        env = dict(os.environ)
        env["HOME"] = str(self.home)
        env["PATH"] = f"{self.shim_dir}{os.pathsep}{env.get('PATH', '')}"
        for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_HOST"):
            env.pop(name, None)
        return env

    def run(self, *argv: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        command = {"orchestra": ORCHESTRA_CMD, "canon": CANON_CMD}.get(argv[0])
        full = [*command, *argv[1:]] if command else list(argv)
        return subprocess.run(
            full, cwd=cwd or self.repo, env=self.env, capture_output=True, text=True, check=False
        )

    def next_step(self, run: str) -> dict[str, object]:
        result = self.run(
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


def build_world() -> World:
    root = Path(tempfile.mkdtemp(prefix="walk-"))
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

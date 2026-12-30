from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra.canon.project import Project
from orchestra.conductor.landing.land_levels import run_land_levels
from orchestra.config.project_config import load_project_config
from orchestra.tuner.evidence.check_signing import sign_result
from orchestra.tuner.evidence.digests import execution_digest, scope_digest
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE
from orchestra.tuner.evidence.levels import build_check_run_payload

EFFORT = "eff"
PHASE = "ph"
CHECK = "shared"

CATALOG = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{{tests}}", "--junitxml={{report}}"]

[checks.shared]
kind = "static"
gate = "block"
command = "test -f src/ok.txt && echo ran >> {marker}"
scope = ["src/**"]
deterministic = true

[levels.pre]
trigger = "commit"
budget = 60
checks = ["shared"]

[levels.lnd]
trigger = "land"
budget = 60
checks = ["shared"]
"""

HOOK = '#!/bin/sh\necho hook > "{marker}"\n'


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)
    return done.stdout.strip()


class World:
    def __init__(self, tmp_path: Path) -> None:
        self.marker = tmp_path / "ran"
        self.hook_marker = tmp_path / "hook"
        self.repo = tmp_path / "repo"
        self.repo.mkdir()
        _git(self.repo, "init", "-q", "-b", "main")
        _git(self.repo, "config", "user.email", "t@example.com")
        _git(self.repo, "config", "user.name", "t")
        hook = self.repo / ".git" / "hooks" / "pre-commit"
        hook.write_text(HOOK.format(marker=self.hook_marker), encoding="utf-8")
        hook.chmod(0o755)
        (self.repo / "src").mkdir()
        (self.repo / "src" / "a.txt").write_text("a", encoding="utf-8")
        (self.repo / "orchestra.toml").write_text(
            CATALOG.format(marker=self.marker), encoding="utf-8"
        )
        self.project: Project = make_project(tmp_path / "store")
        create(self.project, "score:effort", EFFORT, {"goal": "g", "kind": "deliver"})
        sections = self.project.schemas().types["score:phase"].sections
        body = "\n\n".join(f"## {name}\n\nText." for name in sections)
        body += "\n\n## Landing\n\n- Base: main\n"
        create(
            self.project,
            "score:phase",
            PHASE,
            {"title": PHASE, "ordinal": 1, "effort": EFFORT},
            body,
        )

    def commit_no_verify(self, message: str) -> str:
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "--no-verify", "-m", message)
        return _git(self.repo, "rev-parse", "HEAD")

    def land(self) -> tuple[str, ...]:
        head = _git(self.repo, "rev-parse", "HEAD")
        return run_land_levels(self.project, self.repo, PHASE, head, EFFORT, base="main")

    def runs(self) -> list[dict]:
        return [r["payload"] for r in self.project.list(CHECK_RUN_TYPE)]


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_SIGNING_KEY", raising=False)
    return World(tmp_path)


def test_no_verify_commit_never_runs_the_hook(world: World) -> None:
    world.commit_no_verify("skip hook")
    assert not world.hook_marker.exists()


def test_land_runs_blocking_check_after_no_verify_commit_and_fails(world: World) -> None:
    world.commit_no_verify("skip hook")
    assert not world.hook_marker.exists()

    failing = world.land()

    assert failing == (CHECK,)
    recorded = [p for p in world.runs() if p["check"] == CHECK]
    assert [p["result"] for p in recorded] == ["fail"]
    assert recorded[0]["trigger"] == "land"
    assert not world.marker.exists()


def test_land_passes_after_the_check_is_fixed(world: World) -> None:
    world.commit_no_verify("skip hook")
    assert world.land() == (CHECK,)

    (world.repo / "src" / "ok.txt").write_text("ok", encoding="utf-8")
    world.commit_no_verify("fix")

    assert world.land() == ()
    assert world.marker.exists()
    head = _git(world.repo, "rev-parse", "HEAD")
    latest = [p for p in world.runs() if p["check"] == CHECK and p["revision"] == head]
    assert [p["result"] for p in latest] == ["pass"]
    assert latest[0].get("reused_from") is None


def test_land_reuses_signed_hook_result_for_no_verify_commit(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = tmp_path / "key"
    subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(key), "-q"],
        check=True,
        capture_output=True,
    )
    blob = " ".join(
        subprocess.check_output(["ssh-keygen", "-y", "-f", str(key)], text=True).split()[:2]
    )
    (world.repo / ".tuner").mkdir()
    (world.repo / ".tuner" / "allowed_signers").write_text(
        f'signer namespaces="tuner-check" {blob}\n', encoding="utf-8"
    )
    world.commit_no_verify("base with signers")
    _git(world.repo, "checkout", "-q", "-b", "feature")
    monkeypatch.setenv("ORCHESTRA_SIGNING_KEY", str(key))
    (world.repo / "src" / "ok.txt").write_text("ok", encoding="utf-8")
    seeded_revision = world.commit_no_verify("seed")
    spec = load_project_config(world.repo).checks[CHECK]
    payload = build_check_run_payload(
        subject=PHASE,
        check=CHECK,
        kind="static",
        trigger="commit",
        levels=("pre",),
        revision=seeded_revision,
        result="pass",
        effort=EFFORT,
        phase=PHASE,
        exit_code=0,
        execution_digest=execution_digest(spec),
        scope_digest=scope_digest(world.repo, spec.scope, seeded_revision),
    )
    payload["signature"] = sign_result(payload, key)
    original = world.project.create(record_type=CHECK_RUN_TYPE, subject=PHASE, payload=payload)
    (world.repo / "notes.txt").write_text("n", encoding="utf-8")
    world.commit_no_verify("unrelated")

    assert world.land() == ()

    assert not world.marker.exists()
    head = _git(world.repo, "rev-parse", "HEAD")
    latest = [p for p in world.runs() if p["check"] == CHECK and p["revision"] == head]
    assert len(latest) == 1
    assert latest[0]["result"] == "pass"
    assert latest[0]["reused_from"] == original["id"]
    assert latest[0]["trigger"] == "land"

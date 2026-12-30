from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.landing.land_levels import run_land_levels
from orchestra.config.project_config import CheckSpec, load_project_config
from orchestra.tuner.evidence.check_signing import SigningError, sign_result
from orchestra.tuner.evidence.digests import execution_digest, scope_digest
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE
from orchestra.tuner.evidence.levels import build_check_run_payload

EFFORT = "eff"
PHASE = "ph"


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def _key(directory: Path, name: str) -> tuple[Path, str]:
    path = directory / name
    subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(path), "-q"],
        check=True,
        capture_output=True,
    )
    public = subprocess.check_output(["ssh-keygen", "-y", "-f", str(path)], text=True).strip()
    return path, " ".join(public.split()[:2])


BASE = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

"""


def _signers(blob: str) -> str:
    return f'signer namespaces="tuner-check" {blob}\n'


def _config(command: str, python: str, other: str) -> str:
    ci = f'[ci]\npython = "{python}"\n\n' if python else ""
    return (
        BASE
        + ci
        + "[checks.lint]\n"
        + 'kind = "static"\n'
        + 'gate = "block"\n'
        + f"command = '{command}'\n"
        + 'scope = ["src/**"]\n'
        + "deterministic = true\n\n"
        + "[checks.other]\n"
        + 'kind = "static"\n'
        + 'gate = "block"\n'
        + f"command = '{other}'\n"
        + 'scope = ["docs/**"]\n'
        + "deterministic = true\n\n"
        + "[levels.lvl]\n"
        + 'trigger = "land"\n'
        + "budget = 60\n"
        + 'checks = ["lint", "other"]\n'
    )


class World:
    def __init__(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, base_trusts: str | None
    ) -> None:
        self.monkeypatch = monkeypatch
        self.keys = tmp_path / "keys"
        self.keys.mkdir()
        self.key, self.blob = _key(self.keys, "k")
        self.stranger, self.stranger_blob = _key(self.keys, "stranger")
        self.marker = tmp_path / "ran"
        self.command = f"echo ran >> {self.marker}"
        self.other_command = f"echo other >> {self.marker}.other"
        self.repo = tmp_path / "repo"
        self.repo.mkdir()
        _git(self.repo, "init", "-q", "-b", "main")
        _git(self.repo, "config", "user.email", "t@example.com")
        _git(self.repo, "config", "user.name", "t")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "a.txt").write_text("a", encoding="utf-8")
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "d.txt").write_text("d", encoding="utf-8")
        if base_trusts is not None:
            blob = self.blob if base_trusts == "self" else self.stranger_blob
            self.write_signers(blob)
        self.write_config("")
        self.base = self.commit("base")
        _git(self.repo, "checkout", "-q", "-b", "feature")
        monkeypatch.setenv("ORCHESTRA_SIGNING_KEY", str(self.key))
        monkeypatch.delenv("CANON_STORE", raising=False)
        self.project: Project = make_project(tmp_path / "store")
        create(self.project, "score:effort", EFFORT, {"goal": "g", "kind": "deliver"})
        sections = self.project.schemas().types["score:phase"].sections
        body = "\n\n".join(f"## {name}\n\nText." for name in sections)
        body += f"\n\n## Landing\n\n- Base: {self.base}\n"
        create(
            self.project,
            "score:phase",
            PHASE,
            {"title": PHASE, "ordinal": 1, "effort": EFFORT},
            body,
        )

    def write_signers(self, *blobs: str) -> None:
        (self.repo / ".tuner").mkdir(exist_ok=True)
        text = "".join(_signers(blob) for blob in blobs)
        (self.repo / ".tuner" / "allowed_signers").write_text(text, encoding="utf-8")

    def write_config(self, python: str) -> None:
        text = _config(self.command, python, self.other_command)
        (self.repo / "orchestra.toml").write_text(text, encoding="utf-8")

    def commit(self, message: str) -> str:
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "--allow-empty", "-m", message)
        return _git(self.repo, "rev-parse", "HEAD")

    def check(self, name: str = "lint") -> CheckSpec:
        return load_project_config(self.repo).checks[name]

    def candidate(
        self, *, revision: str, signer: Path | None = None, python: str | None = None
    ) -> Record:
        spec = self.check()
        payload = build_check_run_payload(
            subject=PHASE,
            check="lint",
            kind="static",
            trigger="land",
            levels=("lvl",),
            revision=revision,
            result="pass",
            effort=EFFORT,
            phase=PHASE,
            exit_code=0,
            execution_digest=execution_digest(spec, python),
            scope_digest=scope_digest(self.repo, spec.scope, revision),
        )
        payload["signature"] = sign_result(payload, signer or self.key)
        return self.project.create(record_type=CHECK_RUN_TYPE, subject=PHASE, payload=payload)

    def head(self) -> str:
        return _git(self.repo, "rev-parse", "HEAD")

    def land(self) -> tuple[str, ...]:
        return run_land_levels(self.project, self.repo, PHASE, self.head(), EFFORT, base=self.base)

    def runs_at_head(self, seeded: Record | None = None) -> list[Record]:
        return [
            r
            for r in self.project.list(CHECK_RUN_TYPE)
            if r["payload"].get("revision") == self.head()
            and (seeded is None or r["id"] != seeded["id"])
        ]

    def lint_runs(self, seeded: Record) -> list[Record]:
        return [r for r in self.runs_at_head(seeded) if r["payload"].get("check") == "lint"]

    def ran(self) -> bool:
        return self.marker.exists()


def _world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, base_trusts: str | None) -> World:
    return World(tmp_path, monkeypatch, base_trusts=base_trusts)


def test_land_does_not_trust_key_added_only_in_working_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch, "stranger")
    seeded = world.candidate(revision=world.base)
    world.write_signers(world.stranger_blob, world.blob)
    world.commit("branch adds its own key")
    assert world.land() == ()
    runs = world.lint_runs(seeded)
    assert len(runs) == 1
    assert world.ran()
    assert runs[0]["payload"].get("reused_from") is None


def test_land_trusts_key_present_at_base(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _world(tmp_path, monkeypatch, "self")
    seeded = world.candidate(revision=world.base)
    world.commit("unrelated")
    assert world.land() == ()
    runs = world.lint_runs(seeded)
    assert len(runs) == 1
    assert not world.ran()
    assert runs[0]["payload"]["reused_from"] == seeded["id"]


def test_land_ignores_key_removed_from_working_tree_but_present_at_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch, "self")
    seeded = world.candidate(revision=world.base)
    (world.repo / ".tuner" / "allowed_signers").unlink()
    world.commit("branch drops signers")
    assert world.land() == ()
    runs = world.lint_runs(seeded)
    assert len(runs) == 1
    assert runs[0]["payload"]["reused_from"] == seeded["id"]


def test_land_refuses_bad_signing_key_and_writes_no_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    world = _world(tmp_path, monkeypatch, "self")
    seeded = world.candidate(revision=world.base)
    world.commit("unrelated")
    bad = tmp_path / "bad_key"
    bad.write_text("not a key\n", encoding="utf-8")
    monkeypatch.setenv("ORCHESTRA_SIGNING_KEY", str(bad))
    try:
        failing = world.land()
    except (SigningError, subprocess.CalledProcessError) as error:
        pytest.fail(f"land raised instead of refusing: {error}")
    captured = capsys.readouterr()
    assert failing
    assert "signing key" in captured.err.lower()
    assert "Traceback" not in captured.err
    assert world.runs_at_head(seeded) == []


def test_land_reports_reuse_disabled_when_base_has_no_allowed_signers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    world = _world(tmp_path, monkeypatch, None)
    world.write_signers(world.blob)
    world.commit("branch adds signers")
    assert world.land() == ()
    captured = capsys.readouterr()
    assert f"reuse disabled: no allowed_signers at {world.base}" in captured.out + captured.err


def test_land_does_not_report_reuse_disabled_when_base_has_allowed_signers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    world = _world(tmp_path, monkeypatch, "self")
    world.commit("noop")
    assert world.land() == ()
    captured = capsys.readouterr()
    assert "reuse disabled" not in captured.out + captured.err


def test_land_reports_signing_disabled_when_no_signing_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    world = _world(tmp_path, monkeypatch, "self")
    world.commit("noop")
    monkeypatch.delenv("ORCHESTRA_SIGNING_KEY")
    monkeypatch.setenv("HOME", str(tmp_path / "empty_home"))
    assert world.land() == ()
    captured = capsys.readouterr()
    assert "signing disabled: no signing key" in captured.out + captured.err


def test_land_reruns_when_ci_python_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch, "self")
    seeded = world.candidate(revision=world.base, python="3.11")
    world.write_config("3.12")
    world.commit("bump python")
    assert world.land() == ()
    runs = world.lint_runs(seeded)
    assert len(runs) == 1
    assert world.ran()
    assert runs[0]["payload"].get("reused_from") is None


def test_land_reuses_when_ci_python_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _world(tmp_path, monkeypatch, "self")
    world.write_config("3.12")
    revision = world.commit("set python")
    seeded = world.candidate(revision=revision, python="3.12")
    world.commit("unrelated")
    assert world.land() == ()
    runs = world.lint_runs(seeded)
    assert len(runs) == 1
    assert not world.ran()
    assert runs[0]["payload"]["reused_from"] == seeded["id"]

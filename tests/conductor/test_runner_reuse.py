from __future__ import annotations

import dataclasses
import json
import subprocess
from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.landing.land_levels import run_land_levels
from orchestra.config.project_config import CheckSpec, load_project_config
from orchestra.tuner.evidence.check_signing import sign_result
from orchestra.tuner.evidence.digests import execution_digest, scope_digest
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE
from orchestra.tuner.evidence.levels import build_check_run_payload
from orchestra.tuner.evidence.sarif import baseline_of, baseline_path, parse_sarif, render_baseline

EFFORT = "eff"
PHASE = "ph"
SCOPE = ("src/**",)

BASE = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

"""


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


def _config(command: str, deterministic: bool, extra_checks: str = "") -> str:
    flag = "true" if deterministic else "false"
    return (
        BASE
        + "[checks.lint]\n"
        + 'kind = "static"\n'
        + 'gate = "block"\n'
        + f"command = '{command}'\n"
        + 'scope = ["src/**"]\n'
        + f"deterministic = {flag}\n\n"
        + extra_checks
        + "[levels.lvl]\n"
        + 'trigger = "land"\n'
        + "budget = 60\n"
        + 'checks = ["lint"'
        + (', "other"' if extra_checks else "")
        + "]\n"
    )


class World:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.keys = tmp_path / "keys"
        self.keys.mkdir()
        self.key, blob = _key(self.keys, "k")
        self.stranger, _ = _key(self.keys, "stranger")
        self.marker = tmp_path / "ran"
        self.command = f"echo ran >> {self.marker}"
        self.repo = tmp_path / "repo"
        self.repo.mkdir()
        _git(self.repo, "init", "-q", "-b", "main")
        _git(self.repo, "config", "user.email", "t@example.com")
        _git(self.repo, "config", "user.name", "t")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "a.txt").write_text("a", encoding="utf-8")
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "d.txt").write_text("d", encoding="utf-8")
        (self.repo / ".tuner").mkdir()
        (self.repo / ".tuner" / "allowed_signers").write_text(
            f'signer namespaces="tuner-check" {blob}\n', encoding="utf-8"
        )
        monkeypatch.setenv("ORCHESTRA_SIGNING_KEY", str(self.key))
        self.configure(deterministic=True)
        self.base = _git(self.repo, "rev-parse", "HEAD")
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

    def configure(
        self, *, deterministic: bool, command: str | None = None, extra: str = ""
    ) -> None:
        text = _config(command or self.command, deterministic, extra)
        (self.repo / "orchestra.toml").write_text(text, encoding="utf-8")
        self.commit("config")

    def commit(self, message: str) -> str:
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "--allow-empty", "-m", message)
        return _git(self.repo, "rev-parse", "HEAD")

    def check(self, name: str = "lint") -> CheckSpec:
        return load_project_config(self.repo).checks[name]

    def candidate(
        self,
        *,
        revision: str,
        result: str = "pass",
        signer: Path | None | bool = True,
        execution: str | None = None,
        scope: str | None = None,
        check: str = "lint",
    ) -> Record:
        spec = self.check(check)
        payload = build_check_run_payload(
            subject=PHASE,
            check=check,
            kind="static",
            trigger="land",
            levels=("lvl",),
            revision=revision,
            result="pass" if result == "pass" else "fail",
            effort=EFFORT,
            phase=PHASE,
            exit_code=0 if result == "pass" else 1,
            execution_digest=execution or execution_digest(spec),
            scope_digest=scope or scope_digest(self.repo, spec.scope, revision),
        )
        if signer is not False:
            key = self.key if signer is True else signer
            assert key is not None
            payload["signature"] = sign_result(payload, key)
        return self.project.create(record_type=CHECK_RUN_TYPE, subject=PHASE, payload=payload)

    def land(self) -> list[Record]:
        head = _git(self.repo, "rev-parse", "HEAD")
        failing = run_land_levels(self.project, self.repo, PHASE, head, EFFORT, base=self.base)
        assert failing == ()
        return [
            r for r in self.project.list(CHECK_RUN_TYPE) if r["payload"].get("revision") == head
        ]

    def new_runs(self, seeded: Record, check: str = "lint") -> list[Record]:
        head = _git(self.repo, "rev-parse", "HEAD")
        return [
            r
            for r in self.project.list(CHECK_RUN_TYPE)
            if r["id"] != seeded["id"]
            and r["payload"].get("check") == check
            and r["payload"].get("revision") == head
        ]

    def ran(self) -> bool:
        return self.marker.exists()


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    monkeypatch.delenv("CANON_STORE", raising=False)
    return World(tmp_path, monkeypatch)


def _land_and_get(world: World, seeded: Record) -> Record:
    world.land()
    runs = world.new_runs(seeded)
    assert len(runs) == 1
    return runs[0]


def test_land_reuses_matching_signed_result_without_running_command(world: World) -> None:
    original = world.candidate(revision=world.commit("seed"))
    world.commit("unrelated")
    reused = _land_and_get(world, original)
    assert not world.ran()
    assert reused["payload"]["result"] == "pass"
    assert reused["payload"]["reused_from"] == original["id"]


def test_land_names_original_record_and_keeps_original_digests(world: World) -> None:
    original = world.candidate(revision=world.commit("seed"))
    reused = _land_and_get(world, original)
    assert reused["payload"].get("reused_from") == original["id"]
    assert reused["payload"]["execution_digest"] == original["payload"]["execution_digest"]
    assert reused["payload"]["scope_digest"] == original["payload"]["scope_digest"]
    assert reused["payload"]["revision"] == _git(world.repo, "rev-parse", "HEAD")


def test_land_reuses_matching_result_after_change_outside_scope(world: World) -> None:
    original = world.candidate(revision=world.commit("seed"))
    (world.repo / "docs" / "d.txt").write_text("changed", encoding="utf-8")
    world.commit("docs only")
    reused = _land_and_get(world, original)
    assert not world.ran()
    assert reused["payload"].get("reused_from") == original["id"]


def test_land_outside_scope_change_leaves_scope_digest_unchanged(world: World) -> None:
    original = world.candidate(revision=world.commit("seed"))
    (world.repo / "docs" / "d.txt").write_text("changed", encoding="utf-8")
    world.commit("docs only")
    reused = _land_and_get(world, original)
    assert reused["payload"]["scope_digest"] == original["payload"]["scope_digest"]
    assert reused["payload"].get("reused_from") == original["id"]


def _assert_reran(world: World, seeded: Record) -> None:
    runs = world.new_runs(seeded)
    assert len(runs) == 1
    assert world.ran()
    assert runs[0]["payload"].get("reused_from") is None
    assert runs[0]["payload"]["result"] == "pass"
    assert runs[0]["payload"].get("execution_digest") == execution_digest(world.check())


def test_land_reruns_when_check_is_not_deterministic(world: World) -> None:
    seeded = world.candidate(revision=world.commit("seed"))
    world.configure(deterministic=False)
    world.land()
    _assert_reran(world, seeded)


def test_land_reruns_when_execution_identity_changed(world: World) -> None:
    other = dataclasses.replace(world.check(), command="echo other")
    seeded = world.candidate(revision=world.commit("seed"), execution=execution_digest(other))
    world.land()
    _assert_reran(world, seeded)


def test_land_reruns_when_scoped_tree_changed(world: World) -> None:
    seeded = world.candidate(revision=world.commit("seed"))
    (world.repo / "src" / "a.txt").write_text("changed", encoding="utf-8")
    world.commit("scoped change")
    world.land()
    _assert_reran(world, seeded)


def test_land_reruns_a_sarif_check_after_its_baseline_loses_an_entry(
    world: World, tmp_path: Path
) -> None:
    report = tmp_path / "report.sarif"
    text = json.dumps(
        {
            "version": "2.1.0",
            "runs": [
                {
                    "results": [
                        {
                            "ruleId": "r",
                            "locations": [
                                {
                                    "physicalLocation": {
                                        "artifactLocation": {"uri": "src/a.txt"},
                                        "region": {"snippet": {"text": "a"}},
                                    }
                                }
                            ],
                        }
                    ]
                }
            ],
        }
    )
    report.write_text(text, encoding="utf-8")
    config = _config(f"{world.command}; cp {report} {{sarif}}", True)
    config = config.replace(
        "deterministic = true\n", "deterministic = true\nsarif = true\nok_exit_codes = [0, 1]\n"
    )
    (world.repo / "orchestra.toml").write_text(config, encoding="utf-8")
    (world.repo / ".gitignore").write_text(".suite/\n", encoding="utf-8")
    baseline = baseline_path(world.repo, "lint")
    baseline.parent.mkdir(parents=True)
    baseline.write_text(render_baseline(baseline_of("lint", parse_sarif(text))), encoding="utf-8")
    seeded = world.candidate(revision=world.commit("seed"))
    baseline.write_text(render_baseline(baseline_of("lint", ())), encoding="utf-8")
    head = world.commit("baseline outside scope")
    failing = run_land_levels(world.project, world.repo, PHASE, head, EFFORT, base=world.base)
    assert failing == ("lint",)
    assert world.ran()
    (run,) = world.new_runs(seeded)
    assert run["payload"]["result"] == "fail"
    assert run["payload"].get("reused_from") is None


def test_land_reruns_when_candidate_is_unsigned(world: World) -> None:
    seeded = world.candidate(revision=world.commit("seed"), signer=False)
    world.land()
    _assert_reran(world, seeded)


def test_land_reruns_when_candidate_signed_by_key_not_allowed(world: World) -> None:
    seeded = world.candidate(revision=world.commit("seed"), signer=world.stranger)
    world.land()
    _assert_reran(world, seeded)


def test_land_reruns_when_original_result_failed(world: World) -> None:
    seeded = world.candidate(revision=world.commit("seed"), result="fail")
    world.land()
    _assert_reran(world, seeded)


def test_land_full_scope_result_for_scoped_check_with_docs_only_diff(world: World) -> None:
    _git(world.repo, "checkout", "-q", "-b", "feature")
    (world.repo / "docs" / "d.txt").write_text("changed", encoding="utf-8")
    world.commit("docs only")
    runs = world.land()
    assert len(runs) == 1
    payload = runs[0]["payload"]
    assert payload["result"] == "pass"
    assert world.ran()
    assert payload["scope_digest"] == scope_digest(
        world.repo, SCOPE, _git(world.repo, "rev-parse", "HEAD")
    )
    assert payload["execution_digest"] == execution_digest(world.check())


def test_land_full_scope_fresh_result_is_signed_when_key_found(world: World) -> None:
    world.commit("noop")
    payload = world.land()[0]["payload"]
    assert str(payload.get("signature", "")).strip()


def test_land_full_scope_records_every_blocking_check_fresh_or_reused(world: World) -> None:
    other = (
        "[checks.other]\n"
        'kind = "static"\n'
        'gate = "block"\n'
        f"command = 'echo other >> {world.marker}.other'\n"
        'scope = ["docs/**"]\n'
        "deterministic = true\n\n"
    )
    world.configure(deterministic=True, extra=other)
    original = world.candidate(revision=world.commit("seed"))
    runs = {r["payload"]["check"]: r["payload"] for r in world.land() if r["id"] != original["id"]}
    assert set(runs) == {"lint", "other"}
    assert runs["lint"].get("reused_from") == original["id"]
    assert runs["other"]["result"] == "pass"
    assert runs["other"]["scope_digest"] == scope_digest(
        world.repo, ("docs/**",), _git(world.repo, "rev-parse", "HEAD")
    )


def test_a_failed_land_check_records_its_output(world: World) -> None:
    world.configure(deterministic=False, command="echo why-it-failed; exit 1")
    head = _git(world.repo, "rev-parse", "HEAD")

    run_land_levels(world.project, world.repo, PHASE, head, EFFORT, base=world.base)

    (run,) = world.project.list(CHECK_RUN_TYPE)
    assert (run.get("body") or "").strip() == "why-it-failed"

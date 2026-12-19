from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort

from orchestra.canon.project import open_store
from orchestra.canon.project_config import load_project_config
from orchestra.conductor.verification.levels.quarantine import (
    quarantine_payload,
    sign_quarantine,
)
from orchestra.tools import Git
from orchestra.views.render import ViewError
from orchestra.views.verification import phase_verification_plan
from tests.interfaces.interfaces_support import invoke

POLICY = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[verification.trust_surface]
paths = ["orchestra.toml", ".semgrep/**"]

[checks.ruff-check]
kind = "static"
command = "ruff check ."
dimension = "architecture"
fidelity = "static"
disposition = "block"

[checks.unit]
kind = "dynamic"
command = "pytest"
dimension = "regression"
fidelity = "unit"
disposition = "block"

[checks.meta-churn]
kind = "static"
command = "true"
dimension = "meta"
fidelity = "static"
disposition = "advise"

[levels.phase]
trigger = "phase-verify"
budget = 120
checks = ["ruff-check", "unit", "meta-churn"]
"""


def _seed_phase_repo(tmp_path: Path) -> tuple[Path, str]:
    project = make_project(tmp_path)
    seed_effort(project, "core", "payments-api")
    phase = project.resolve("score:phase", "payments-api")
    project.update(phase["id"], body=f"{phase.get('body') or ''}\n\n## Landing\n")
    (tmp_path / ".git" / "info" / "exclude").write_text(".canon/\n")
    (tmp_path / "orchestra.toml").write_text(POLICY, encoding="utf-8")
    git = Git(tmp_path)
    git.text("branch", "-M", "main")
    git.text("add", "orchestra.toml")
    git.text("commit", "-qm", "Seed policy")

    git.text("switch", "-c", "phase/payments-api")
    (tmp_path / ".semgrep").mkdir()
    (tmp_path / ".semgrep" / "rule.yml").write_text("rules: []\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    git.text("add", ".semgrep/rule.yml", "app.py")
    git.text("commit", "-qm", "Phase changes")
    head = git.head()

    project.create(
        record_type="score:blueprint",
        subject="payments-api",
        payload={
            "phase": "payments-api",
            "effort": "core",
            "domain": "api-data",
            "requirements": ["R1"],
            "template_version": 1,
            "contract_sha256": "sha256:0",
        },
        body=(
            "## Contract\n\n### Requirements\n\n- **R1:** API behaves cleanly.\n\n"
            "## Implementation Plan\n\n- Add endpoints.\n"
        ),
    )
    project.create(
        record_type="tuner:check-run",
        subject="payments-api-ruff-check",
        payload={
            "phase": "payments-api",
            "criterion_id": "ruff-check",
            "check": "ruff-check",
            "trigger": "phase-verify",
            "revision": head,
            "result": "pass",
            "method": "check",
            "effort": "core",
            "signed_by": "",
            "runner": "orchestra",
        },
    )
    return tmp_path, head


def test_view_verification_phase_renders_grouped_plan_read_only(tmp_path: Path) -> None:
    root, head = _seed_phase_repo(tmp_path)
    db_file = root / ".canon" / "canon.db"
    before_bytes = db_file.read_bytes()

    result = invoke("orchestra", ["view", "verification", "--phase", "payments-api"], root)

    assert result.code == 0, result.err
    assert "# Verification Plan: payments-api" in result.out
    assert "Domain: `api-data`" in result.out
    assert f"Head: `{head}`" in result.out
    assert "## Block" in result.out
    assert "## Surface" in result.out
    assert "## Advisory" in result.out
    assert "[passed] `check:ruff-check`" in result.out
    assert "[not-run] `check:unit`" in result.out
    assert "[unbacked] `domain:api-data:boundary`" in result.out
    assert "[flagged] `trust:.semgrep/rule.yml`" in result.out
    assert db_file.read_bytes() == before_bytes


def test_view_verification_phase_json_output(tmp_path: Path) -> None:
    root, head = _seed_phase_repo(tmp_path)

    result = invoke(
        "orchestra", ["view", "verification", "--phase", "payments-api", "--json"], root
    )

    assert result.code == 0, result.err
    assert result.err == "", result.err
    payload = json.loads(result.out)
    assert payload["phase"] == "payments-api"
    assert payload["domain"] == "api-data"
    assert payload["head"] == head
    assert payload["trust_surface_hits"] == [".semgrep/rule.yml"]
    assert payload["summary"]["unbacked"] >= 1
    by_id = {item["id"]: item for item in payload["obligations"]}
    assert by_id["check:ruff-check"]["status"] == "passed"
    assert by_id["domain:api-data:boundary"]["status"] == "unbacked"
    assert by_id["trust:.semgrep/rule.yml"]["disposition"] == "surface"


def test_view_verification_rejects_invalid_flag_combinations(tmp_path: Path) -> None:
    root, _ = _seed_phase_repo(tmp_path)

    bad_view = invoke("orchestra", ["view", "status", "--phase", "payments-api"], root)
    assert bad_view.code == 2

    bad_json = invoke("orchestra", ["view", "verification", "--json"], root)
    assert bad_json.code == 2

    missing = invoke("orchestra", ["view", "verification", "--phase", "does-not-exist"], root)
    assert missing.code == 1


def test_view_verification_respects_signed_quarantine_and_effort_kind(tmp_path: Path) -> None:
    root, _ = _seed_phase_repo(tmp_path)
    key = tmp_path / "approver_key"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
        check=True,
    )
    pub = Path(f"{key}.pub").read_text(encoding="utf-8").strip()
    git = Git(root)
    git.text("checkout", "-q", "main")
    (root / ".tuner").mkdir(exist_ok=True)
    (root / ".tuner" / "allowed_signers").write_text(
        f'ada namespaces="tuner-quarantine" {pub}\n',
        encoding="utf-8",
    )
    git.text("add", ".tuner/allowed_signers")
    git.text("commit", "-qm", "Add allowed signers")
    git.text("checkout", "-q", "phase/payments-api")

    project = open_store(root)
    efforts = [r for r in project.records() if r["record_type"] == "score:effort"]
    project.supersede(
        efforts[-1]["id"],
        record_type="score:effort",
        expected_revision=efforts[-1]["revision"],
        payload={"goal": "Repair payments API", "kind": "repair"},
        body="",
    )
    tomorrow = (datetime.now(timezone.utc).date() + timedelta(days=2)).isoformat()
    q_payload = sign_quarantine(
        quarantine_payload(
            load_project_config(root),
            check="ruff-check",
            reason="Known flake under repair",
            approver="ada",
            expires=tomorrow,
        ),
        key,
    )
    project.create(
        record_type="tuner:quarantine",
        subject="ruff-check",
        payload=q_payload,
    )

    result = invoke(
        "orchestra", ["view", "verification", "--phase", "payments-api", "--json"], root
    )

    assert result.code == 0, result.err
    assert result.err == "", result.err
    payload = json.loads(result.out)
    assert payload["kind"] == "repair"
    by_id = {item["id"]: item for item in payload["obligations"]}
    assert by_id["check:ruff-check"]["disposition"] == "advise"
    assert "quarantined" in by_id["check:ruff-check"]["detail"]


def test_view_verification_verifies_quarantine_under_external_store_and_drops_foreign_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _ = _seed_phase_repo(tmp_path / "code")
    key = tmp_path / "approver_key"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
        check=True,
    )
    pub = Path(f"{key}.pub").read_text(encoding="utf-8").strip()
    git = Git(root)
    git.text("checkout", "-q", "main")
    (root / ".tuner").mkdir(exist_ok=True)
    (root / ".tuner" / "allowed_signers").write_text(
        f'ada namespaces="tuner-quarantine" {pub}\n',
        encoding="utf-8",
    )
    git.text("add", ".tuner/allowed_signers")
    git.text("commit", "-qm", "Add allowed signers")
    git.text("checkout", "-q", "phase/payments-api")

    external_store = tmp_path / "global-canon-home" / "store-dir"
    external_store.mkdir(parents=True)
    (root / ".canon").rename(external_store / ".canon")
    monkeypatch.setenv("CANON_STORE", str(external_store / ".canon"))

    project = open_store(external_store)
    tomorrow = (datetime.now(timezone.utc).date() + timedelta(days=2)).isoformat()
    q_payload = sign_quarantine(
        quarantine_payload(
            load_project_config(root),
            check="ruff-check",
            reason="Verified under global store",
            approver="ada",
            expires=tomorrow,
        ),
        key,
    )
    project.create(record_type="tuner:quarantine", subject="ruff-check", payload=q_payload)

    result = invoke(
        "orchestra", ["view", "verification", "--phase", "payments-api", "--json"], root
    )
    assert result.code == 0, result.err
    assert result.err == "", result.err
    by_id = {item["id"]: item for item in json.loads(result.out)["obligations"]}
    assert by_id["check:ruff-check"]["disposition"] == "advise"
    assert "quarantined" in by_id["check:ruff-check"]["detail"]

    foreign_repo = tmp_path / "foreign"
    foreign_repo.mkdir()
    foreign_git = Git(foreign_repo)
    foreign_git.text("init", "-q", "-b", "main")
    foreign_git.text("config", "user.email", "t@example.com")
    foreign_git.text("config", "user.name", "t")
    (foreign_repo / "orchestra.toml").write_text(POLICY, encoding="utf-8")
    foreign_git.text("add", "orchestra.toml")
    foreign_git.text("commit", "-qm", "Seed foreign policy")
    foreign_git.text("switch", "-c", "phase/payments-api")
    (foreign_repo / "app.py").write_text("y = 2\n", encoding="utf-8")
    foreign_git.text("add", "app.py")
    foreign_git.text("commit", "-qm", "Foreign phase commit")
    phases = [r for r in project.records() if r["record_type"] == "score:phase"]
    latest_phase = phases[-1]
    project.supersede(
        latest_phase["id"],
        record_type="score:phase",
        expected_revision=latest_phase["revision"],
        payload=latest_phase["payload"],
        body=(
            "## Problem\n\nText.\n\n## Approach\n\nText.\n\n## Exit criteria\n\nText.\n\n"
            f"## Landing\n\n- Repo: `{foreign_repo}`\n"
            "- Branch: phase/payments-api\n- Base: main\n"
        ),
    )

    foreign_result = invoke(
        "orchestra", ["view", "verification", "--phase", "payments-api", "--json"], root
    )
    assert foreign_result.code == 0, foreign_result.err
    foreign_by_id = {item["id"]: item for item in json.loads(foreign_result.out)["obligations"]}
    assert foreign_by_id["check:ruff-check"]["disposition"] == "block"


def test_view_verification_fails_without_effort(tmp_path: Path) -> None:
    root, _ = _seed_phase_repo(tmp_path)
    project = open_store(root)
    records = [r for r in project.records() if r["record_type"] != "score:effort"]

    with pytest.raises(ViewError, match="not found for phase"):
        phase_verification_plan(records, root, "payments-api")


def test_view_verification_reports_a_missing_landing_section(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    seed_effort(project, "core", "payments-api")

    with pytest.raises(ViewError, match="phase 'payments-api' has no ## Landing section"):
        phase_verification_plan(project.records(), tmp_path, "payments-api")


def test_view_verification_fails_when_phase_branch_missing(tmp_path: Path) -> None:
    root, _ = _seed_phase_repo(tmp_path)
    git = Git(root)
    git.text("checkout", "-q", "main")
    git.text("branch", "-D", "phase/payments-api")

    result = invoke("orchestra", ["view", "verification", "--phase", "payments-api"], root)

    assert result.code != 0
    assert "does not resolve" in result.err


def test_view_verification_fails_when_base_ref_missing(tmp_path: Path) -> None:
    root, _ = _seed_phase_repo(tmp_path)
    git = Git(root)
    git.text("branch", "-m", "main", "other-base")

    result = invoke("orchestra", ["view", "verification", "--phase", "payments-api"], root)

    assert result.code != 0
    assert "base ref 'main'" in result.err


def test_view_verification_loads_head_config_and_fails_when_missing_at_head(
    tmp_path: Path,
) -> None:
    root, _ = _seed_phase_repo(tmp_path)
    git = Git(root)
    # Remove orchestra.toml on the phase branch HEAD while leaving a dirty worktree file or missing config
    git.text("rm", "-q", "orchestra.toml")
    git.text("commit", "-qm", "Remove policy at HEAD")

    result = invoke("orchestra", ["view", "verification", "--phase", "payments-api"], root)

    assert result.code != 0
    assert "orchestra.toml" in result.err

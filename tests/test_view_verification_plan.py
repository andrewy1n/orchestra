from __future__ import annotations

import json
from pathlib import Path

from canon_support import make_project, seed_effort
from interfaces.interfaces_support import invoke

from orchestra.tools import Git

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

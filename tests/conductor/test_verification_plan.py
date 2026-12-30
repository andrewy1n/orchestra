from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort

from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.landing.landing import phase_place
from orchestra.conductor.verification.check import run_standing_constraint_check
from orchestra.conductor.verification.plan import VerificationPlan, resolve_verification_plan
from orchestra.conductor.verification.standing_constraints import (
    criterion_id,
    phase_changed_paths,
)
from orchestra.config.project_config import (
    DEFAULT_DOMAIN_PROFILES,
    DEFAULT_RUNNER,
    CheckSpec,
    LevelSpec,
    ProjectConfig,
    ProjectConfigError,
    TrustSurfaceSpec,
    VerificationConfig,
)
from orchestra.score.planning.blueprint import Blueprint, compute_contract_sha256, read_blueprint
from orchestra.score.planning.phase import Phase, current_phase_model
from orchestra.score.planning.work_item import WorkItem
from orchestra.tools import Git

HEAD = "deadbeef1234567890"
BASE = "cafebabe0987654321"


def _record(
    record_id: str,
    record_type: str,
    subject: str,
    payload: JsonObject,
    *,
    body: str = "",
    state: str = "active",
) -> Record:
    return {
        "id": record_id,
        "record_type": record_type,
        "subject": subject,
        "payload": payload,
        "body": body,
        "lifecycle_state": state,
        "relationships": {},
        "revision": f"sha256:{hashlib.sha256(record_id.encode()).hexdigest()}",
        "recorded_at": "2026-12-08T00:00:00+00:00",
    }


def _phase(subject: str = "payments-api") -> Phase:
    payload: JsonObject = {"title": "Payments API", "ordinal": 1, "effort": "core"}
    raw = _record("rec-phase-1", "score:phase", subject, payload)
    return Phase(
        id="rec-phase-1",
        subject=subject,
        title="Payments API",
        ordinal=1,
        effort="core",
        milestone=None,
        weight=None,
        oracle_policy=None,
        body="",
        record=raw,
    )


def _blueprint(
    *,
    phase: str = "payments-api",
    domain: str = "api-data",
    requirements: tuple[str, ...] = ("R1",),
    standing_constraints: tuple[str, ...] = (),
) -> Blueprint:
    contract = "\n".join(f"- **{req}:** Behavior {req} holds." for req in requirements)
    raw = _record(
        "rec-bp-1",
        "score:blueprint",
        phase,
        {
            "phase": phase,
            "effort": "core",
            "domain": domain,
            "requirements": list(requirements),
            "standing_constraints": list(standing_constraints),
            "template_version": 1,
            "contract_sha256": "sha256:0",
        },
        body=f"## Contract\n\n{contract}\n\n## Implementation Plan\n\n- Build it.\n",
    )
    return Blueprint(
        record=raw,
        phase=phase,
        effort="core",
        domain=domain,
        requirements=requirements,
        artifacts=(),
        standing_constraints=standing_constraints,
        protected_paths=(),
        contract_sha256="sha256:0",
        contract=contract,
        implementation_plan="- Build it.",
    )


def _work_item(
    subject: str = "wi-1",
    *,
    phase: str = "payments-api",
    requirements: tuple[str, ...] = ("R1",),
) -> WorkItem:
    raw = _record(
        f"rec-{subject}",
        "score:work-item",
        subject,
        {
            "title": subject,
            "assignee": "agent",
            "effort": "core",
            "phase": phase,
            "requirements": list(requirements),
        },
        state="planned",
    )
    return WorkItem(
        id=raw["id"],
        subject=subject,
        lifecycle_state="planned",
        title=subject,
        assignee="agent",
        effort="core",
        phase=phase,
        kind="deliver",
        executor=None,
        requirements=requirements,
        touches=(),
        decisions=(),
        source_reviews=(),
        depends_on=(),
        size=None,
        estimate_minutes=None,
        profile=None,
        needs=(),
        attempts=0,
        write_root="",
        dispatch_id=None,
        dispatch_started_at=None,
        record=raw,
    )


def _config(checks: dict[str, CheckSpec], levels: dict[str, LevelSpec]) -> ProjectConfig:
    return ProjectConfig(
        runner=DEFAULT_RUNNER,
        land_adapter="none",
        land_configured=False,
        merge_policy="human",
        verify_config={},
        land_config={},
        replay_technique="unit",
        small_wave_budget_minutes=15,
        checks=checks,
        levels=levels,
        verification=VerificationConfig(
            trust_surface=TrustSurfaceSpec(paths=("orchestra.toml",)),
            domains=dict(DEFAULT_DOMAIN_PROFILES),
        ),
    )


def _check_run(
    record_id: str,
    *,
    criterion: str,
    result: str = "pass",
    check: str | None = None,
    method: str = "check",
    subject: str | None = None,
    trigger: str | None = "phase-verify",
    runner: str = "orchestra",
) -> Record:
    payload: JsonObject = {
        "phase": "payments-api",
        "criterion_id": criterion,
        "revision": HEAD,
        "result": result,
        "method": method,
        "effort": "core",
        "signed_by": "",
        "runner": runner,
    }
    if check is not None:
        payload["check"] = check
    if trigger is not None:
        payload["trigger"] = trigger
    return _record(record_id, "tuner:check-run", subject or criterion, payload)


def test_resolve_phase_plan_joins_catalog_surface_filters_constraints_gaps_and_trust() -> None:
    checks = {
        "ruff-check": CheckSpec(
            id="ruff-check",
            kind="static",
            command="ruff check .",
            scope=("**/*.py",),
            dimension="architecture",
            fidelity="static",
            disposition="block",
        ),
        "frontend-lint": CheckSpec(
            id="frontend-lint",
            kind="static",
            command="npm run lint",
            scope=("dashboard/**",),
            dimension="architecture",
            fidelity="static",
            disposition="block",
        ),
        "billing-contract": CheckSpec(
            id="billing-contract",
            kind="dynamic",
            command="pytest tests/billing",
            dimension="boundary",
            fidelity="boundary",
            disposition="block",
            surfaces=("billing-api",),
        ),
        "ui-smoke": CheckSpec(
            id="ui-smoke",
            kind="dynamic",
            command="pytest tests/ui",
            dimension="integration",
            fidelity="system",
            disposition="surface",
            surfaces=("other-ui",),
        ),
        "unit": CheckSpec(
            id="unit",
            kind="dynamic",
            command="pytest",
            dimension="regression",
            fidelity="unit",
            disposition="block",
        ),
        "review": CheckSpec(
            id="review",
            kind="review",
            plugin="review",
            dimension="behavior",
            fidelity="judgment",
            disposition="block",
        ),
        "meta-churn": CheckSpec(
            id="meta-churn",
            kind="static",
            command="true",
            dimension="meta",
            fidelity="static",
            disposition="advise",
        ),
    }
    levels = {
        "phase": LevelSpec(
            name="phase",
            trigger="phase-verify",
            budget=120,
            checks=tuple(checks),
        )
    }
    config = _config(checks, levels)
    comp = _record(
        "rec-comp",
        "composer:component",
        "billing",
        {"area": "payments", "module_prefixes": ["orchestra/billing"]},
        body="## Responsibility\n\nBilling.\n",
    )
    iface = _record(
        "rec-iface",
        "composer:interface",
        "billing-api",
        {"connects": ["billing"]},
        body="## Provides\n\nCharge API.\n",
    )
    constraint = _record(
        "rec-sc-1",
        "score:standing-constraint",
        "idempotent-charges",
        {"area": "payments", "rule": "Charges stay idempotent", "check": "pytest -k idempotent"},
        body="## Basis\n\nNo double charges.\n",
    )
    runs = [
        _check_run("rec-run-ruff", criterion="ruff-check", check="ruff-check", result="pass"),
        _check_run(
            "rec-run-billing",
            criterion="billing-contract",
            check="billing-contract",
            result="pass",
        ),
        _check_run("rec-run-unit", criterion="unit", check="unit", result="pass"),
        _check_run(
            "rec-run-review",
            criterion="payments-api-review",
            subject="payments-api-review",
            method="review",
            result="pass",
        ),
        _check_run(
            "rec-run-sc",
            criterion=criterion_id("rec-sc-1"),
            subject="rec-sc-1",
            result="pass",
        ),
    ]
    plan: VerificationPlan = resolve_verification_plan(
        config=config,
        records=[comp, iface, constraint, *runs],
        phase=_phase(),
        blueprint=_blueprint(domain="api-data", requirements=("R1",)),
        changed_paths=["orchestra/billing/charge.py", ".semgrep/rule.yml"],
        head=HEAD,
        base=BASE,
        scope="phase",
        base_trust_paths=("orchestra.toml", ".semgrep/**"),
    )

    ids = {ob.id: ob for ob in plan.obligations}
    assert "check:ruff-check" in ids
    assert "check:billing-contract" in ids
    assert "check:frontend-lint" not in ids
    assert "check:ui-smoke" not in ids
    assert ids["req:R1"].status == "passed"
    assert ids["inv:idempotent-charges"].status == "passed"
    assert ids["trust:.semgrep/rule.yml"].disposition == "surface"
    assert ids["trust:.semgrep/rule.yml"].status == "flagged"
    assert plan.trust_surface_hits == (".semgrep/rule.yml",)
    assert ids["check:meta-churn"] in plan.advisory
    assert plan.unbacked == ()


def test_resolve_phase_plan_surfaces_unbacked_domain_dimensions_and_quarantine() -> None:
    checks = {
        "unit": CheckSpec(
            id="unit",
            kind="dynamic",
            command="pytest",
            dimension="regression",
            fidelity="unit",
            disposition="block",
        ),
        "lint": CheckSpec(
            id="lint",
            kind="static",
            command="ruff check .",
            dimension="architecture",
            fidelity="static",
            disposition="block",
        ),
    }
    levels = {
        "phase": LevelSpec(
            name="phase", trigger="phase-verify", budget=120, checks=("unit", "lint")
        )
    }
    config = _config(checks, levels)
    plan = resolve_verification_plan(
        config=config,
        records=[],
        phase=_phase(),
        blueprint=_blueprint(domain="api-data", requirements=("R1",)),
        changed_paths=["src/app.py"],
        head=HEAD,
        base=BASE,
        scope="phase",
        quarantined=frozenset({"lint"}),
    )

    ids = {ob.id: ob for ob in plan.obligations}
    assert ids["check:lint"].disposition == "advise"
    assert "quarantined" in ids["check:lint"].detail
    assert ids["domain:api-data:boundary"].status == "unbacked"
    assert ids["domain:api-data:boundary"].disposition == "surface"
    assert ids["domain:api-data:behavior"].status == "unbacked"
    assert {ob.id for ob in plan.unbacked} == {
        "domain:api-data:behavior",
        "domain:api-data:boundary",
    }


def test_repair_escalates_meta_base_replay_and_open_finding_fails_review() -> None:
    checks = {
        "unit": CheckSpec(
            id="unit",
            kind="dynamic",
            command="pytest",
            dimension="regression",
            fidelity="unit",
            disposition="block",
        ),
        "review": CheckSpec(
            id="review",
            kind="review",
            plugin="review",
            dimension="behavior",
            fidelity="judgment",
            disposition="block",
        ),
        "meta-base-replay": CheckSpec(
            id="meta-base-replay",
            kind="dynamic",
            plugin="meta-base-replay",
            dimension="meta",
            fidelity="unit",
            disposition="surface",
        ),
    }
    levels = {
        "phase": LevelSpec(
            name="phase",
            trigger="phase-verify",
            budget=120,
            checks=("unit", "review", "meta-base-replay"),
        )
    }
    finding = _record(
        "rec-finding",
        "tuner:finding",
        "missing-test",
        {"phase": "payments-api", "effort": "core", "needs": "human", "claim": "gap"},
        state="asserted",
    )
    runs = [
        _check_run("rec-run-unit", criterion="unit", check="unit", result="pass"),
        _check_run(
            "rec-run-review",
            criterion="payments-api-review",
            subject="payments-api-review",
            method="review",
            result="pass",
        ),
        _check_run(
            "rec-run-replay",
            criterion="meta-base-replay",
            check="meta-base-replay",
            result="fail",
        ),
    ]
    plan = resolve_verification_plan(
        config=_config(checks, levels),
        records=[finding, *runs],
        phase=_phase(),
        blueprint=_blueprint(domain="general", requirements=("R1",)),
        changed_paths=["tests/test_x.py"],
        head=HEAD,
        base=BASE,
        scope="phase",
        kind="repair",
        base_replay_positive=True,
    )

    ids = {ob.id: ob for ob in plan.obligations}
    assert ids["check:meta-base-replay"].disposition == "block"
    assert ids["check:meta-base-replay"].status == "failed"
    assert ids["check:review"].status == "failed"
    assert ids["req:R1"].status == "failed"


def test_task_scope_resolves_only_task_close_checks_and_task_requirements() -> None:
    checks = {
        "ruff-check": CheckSpec(
            id="ruff-check",
            kind="static",
            command="ruff check .",
            dimension="architecture",
            fidelity="static",
            disposition="block",
        ),
        "test-orchestra": CheckSpec(
            id="test-orchestra",
            kind="dynamic",
            command="pytest",
            dimension="regression",
            fidelity="system",
            disposition="block",
        ),
    }
    levels = {
        "task": LevelSpec(name="task", trigger="task-close", budget=60, checks=("ruff-check",)),
        "phase": LevelSpec(
            name="phase", trigger="phase-verify", budget=600, checks=("test-orchestra",)
        ),
    }
    runs = [
        _check_run(
            "rec-run-ruff",
            criterion="ruff-check",
            check="ruff-check",
            subject="wi-1",
            trigger="task-close",
            result="pass",
        )
    ]
    plan = resolve_verification_plan(
        config=_config(checks, levels),
        records=runs,
        phase=_phase(),
        blueprint=_blueprint(domain="api-data", requirements=("R1", "R2")),
        work_item=_work_item("wi-1", requirements=("R1",)),
        changed_paths=["orchestra/a.py"],
        head=HEAD,
        base=BASE,
        scope="task",
    )

    ids = {ob.id: ob for ob in plan.obligations}
    assert set(ids) == {"check:ruff-check", "req:R1"}
    assert ids["check:ruff-check"].status == "passed"
    assert ids["req:R1"].verifiers == ()
    assert ids["req:R1"].status == "unbacked"
    assert [ob.id for ob in plan.unbacked] == ["req:R1"]
    assert plan.trust_surface_hits == ()


def test_requirement_backing_ignores_static_checks_and_uses_criterion_run_plus_dynamic() -> None:
    checks = {
        "ruff-check": CheckSpec(
            id="ruff-check",
            kind="static",
            command="ruff check .",
            dimension="architecture",
            fidelity="static",
            disposition="block",
        ),
        "unit": CheckSpec(
            id="unit",
            kind="dynamic",
            command="pytest",
            dimension="regression",
            fidelity="unit",
            disposition="block",
        ),
    }
    levels = {
        "phase": LevelSpec(
            name="phase",
            trigger="phase-verify",
            budget=600,
            checks=("ruff-check", "unit"),
        )
    }
    runs = [
        _check_run(
            "rec-run-ruff",
            criterion="ruff-check",
            check="ruff-check",
            subject="payments-api",
            result="pass",
        ),
        _check_run(
            "rec-run-unit",
            criterion="unit",
            check="unit",
            subject="payments-api",
            result="pass",
        ),
    ]
    plan = resolve_verification_plan(
        config=_config(checks, levels),
        records=runs,
        phase=_phase(),
        blueprint=_blueprint(domain="general", requirements=("R1", "R2")),
        changed_paths=["orchestra/a.py"],
        head=HEAD,
        base=BASE,
        scope="phase",
    )

    ids = {ob.id: ob for ob in plan.obligations}
    assert ids["req:R1"].verifiers == ("unit",)
    assert ids["req:R1"].status == "passed"
    assert ids["req:R2"].verifiers == ("unit",)
    assert ids["req:R2"].status == "passed"

    failing_r1 = _check_run(
        "rec-run-r1-fail",
        criterion="R1",
        subject="payments-api",
        result="fail",
    )
    failing_plan = resolve_verification_plan(
        config=_config(checks, levels),
        records=[*runs, failing_r1],
        phase=_phase(),
        blueprint=_blueprint(domain="general", requirements=("R1", "R2")),
        changed_paths=["orchestra/a.py"],
        head=HEAD,
        base=BASE,
        scope="phase",
    )

    failing_ids = {ob.id: ob for ob in failing_plan.obligations}
    assert failing_ids["req:R1"].verifiers == ("R1",)
    assert failing_ids["req:R1"].status == "failed"
    assert failing_ids["req:R2"].status == "passed"


def test_unknown_blueprint_domain_raises_and_missing_blueprint_produces_gap() -> None:
    checks = {
        "unit": CheckSpec(
            id="unit",
            kind="dynamic",
            command="pytest",
            dimension="regression",
            fidelity="unit",
            disposition="block",
        )
    }
    levels = {
        "phase": LevelSpec(name="phase", trigger="phase-verify", budget=120, checks=("unit",))
    }
    limited_config = ProjectConfig(
        runner=DEFAULT_RUNNER,
        land_adapter="none",
        land_configured=False,
        merge_policy="human",
        verify_config={},
        land_config={},
        replay_technique="unit",
        small_wave_budget_minutes=15,
        checks=checks,
        levels=levels,
        verification=VerificationConfig(
            trust_surface=TrustSurfaceSpec(paths=("orchestra.toml",)),
            domains={"general": DEFAULT_DOMAIN_PROFILES["general"]},
        ),
    )

    with pytest.raises(ProjectConfigError, match="unknown verification domain"):
        resolve_verification_plan(
            config=limited_config,
            records=[],
            phase=_phase(),
            blueprint=_blueprint(domain="api-data", requirements=("R1",)),
            changed_paths=["orchestra/a.py"],
            head=HEAD,
            base=BASE,
            scope="phase",
        )

    plan = resolve_verification_plan(
        config=_config(checks, levels),
        records=[],
        phase=_phase(),
        blueprint=None,
        changed_paths=["orchestra/a.py"],
        head=HEAD,
        base=BASE,
        scope="phase",
    )
    assert plan.domain is None
    ids = {ob.id: ob for ob in plan.obligations}
    assert set(ids) == {"check:unit", "domain:missing-blueprint"}
    assert ids["domain:missing-blueprint"].status == "unbacked"
    assert ids["domain:missing-blueprint"].disposition == "surface"
    assert [ob.id for ob in plan.unbacked] == ["domain:missing-blueprint"]


def test_plan_and_standing_constraint_check_share_area_matched_pin_resolution(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path)
    (tmp_path / ".git" / "info" / "exclude").write_text(".canon/\n", encoding="utf-8")
    (tmp_path / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]\n',
        encoding="utf-8",
    )
    git = Git(tmp_path)
    git.text("branch", "-M", "main")
    git.text("add", "orchestra.toml")
    git.text("commit", "-qm", "Seed repo")
    git.text("switch", "-c", "phase/payments-api")
    (tmp_path / "orchestra" / "payments").mkdir(parents=True)
    (tmp_path / "orchestra" / "payments" / "refunds.py").write_text("x = 1\n", encoding="utf-8")
    git.text("add", "orchestra/payments/refunds.py")
    git.text("commit", "-qm", "Add refunds module")
    head = git.head()
    base = git.text("rev-parse", "main").strip()

    seed_effort(project, "core", "payments-api")
    initial_phase = [r for r in project.records() if r["record_type"] == "score:phase"][-1]
    base_body = str(initial_phase.get("body", "")).rstrip()
    project.supersede(
        initial_phase["id"],
        record_type="score:phase",
        expected_revision=initial_phase["revision"],
        payload=initial_phase["payload"],
        body=(
            f"{base_body}\n\n## Landing\n\n- Repo: `{tmp_path}`\n"
            "- Branch: phase/payments-api\n- Base: main\n"
        ),
    )
    project.create(
        record_type="composer:area",
        subject="payments",
        payload={"title": "Payments"},
        body="## Scope\n\nPayments.\n",
    )
    project.create(
        record_type="composer:component",
        subject="billing",
        payload={"area": "payments", "module_prefixes": ["orchestra/payments"]},
        body="## Responsibility\n\nBilling.\n",
    )
    constraint = project.create(
        record_type="score:standing-constraint",
        subject="stripe-isolation",
        payload={
            "area": "payments",
            "rule": "Keep Stripe isolated.",
            "check": "true",
        },
        body="## Basis\n\nKeep SDK contained.\n",
    )
    contract = "- **R1:** Keep Stripe isolated.\n"
    blueprint_rec = project.create(
        record_type="score:blueprint",
        subject="payments-api",
        payload={
            "phase": "payments-api",
            "effort": "core",
            "domain": "general",
            "requirements": ["R1"],
            "standing_constraints": [],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(contract),
        },
        body=f"## Contract\n\n{contract}\n## Implementation Plan\n\n- Build.\n",
    )

    phase_model = current_phase_model("payments-api", project.records())
    assert phase_model is not None
    blueprint_model = read_blueprint(blueprint_rec)

    before = resolve_verification_plan(
        config=_config({}, {}),
        records=project.records(),
        phase=phase_model,
        blueprint=blueprint_model,
        changed_paths=["orchestra/payments/refunds.py"],
        head=head,
        base=base,
        scope="phase",
    )
    before_ids = {ob.id: ob for ob in before.obligations}
    assert before_ids["inv:stripe-isolation"].status == "not-run"
    assert before_ids["inv:stripe-isolation"].verifiers == (criterion_id(constraint["id"]),)

    check_result = run_standing_constraint_check(
        project=project,
        name="stripe-isolation",
        phase="payments-api",
        cwd=tmp_path,
    )
    assert check_result.exit_code == 0

    after = resolve_verification_plan(
        config=_config({}, {}),
        records=project.records(),
        phase=phase_model,
        blueprint=blueprint_model,
        changed_paths=["orchestra/payments/refunds.py"],
        head=head,
        base=base,
        scope="phase",
    )
    after_ids = {ob.id: ob for ob in after.obligations}
    assert after_ids["inv:stripe-isolation"].status == "passed"


def test_non_bulleted_landing_base_agrees_between_plan_and_standing_constraint_runner(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path)
    (tmp_path / ".git" / "info" / "exclude").write_text(".canon/\n", encoding="utf-8")
    (tmp_path / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]\n',
        encoding="utf-8",
    )
    git = Git(tmp_path)
    git.text("branch", "-M", "release")
    git.text("add", "orchestra.toml")
    git.text("commit", "-qm", "Seed release base")
    git.text("switch", "-c", "phase/payments-api")
    (tmp_path / "orchestra" / "payments").mkdir(parents=True)
    (tmp_path / "orchestra" / "payments" / "refunds.py").write_text("x = 1\n", encoding="utf-8")
    git.text("add", "orchestra/payments/refunds.py")
    git.text("commit", "-qm", "Add refunds module")
    # Point main at phase HEAD so falling back to "main" would produce an empty diff.
    git.text("branch", "-f", "main", "HEAD")

    seed_effort(project, "core", "payments-api")
    initial_phase = [r for r in project.records() if r["record_type"] == "score:phase"][-1]
    base_body = str(initial_phase.get("body", "")).rstrip()
    project.supersede(
        initial_phase["id"],
        record_type="score:phase",
        expected_revision=initial_phase["revision"],
        payload=initial_phase["payload"],
        body=(
            f"{base_body}\n\n## Landing\n\nRepo: {tmp_path}\n"
            "Branch: phase/payments-api\nBase: release\n"
        ),
    )
    project.create(
        record_type="composer:area",
        subject="payments",
        payload={"title": "Payments"},
        body="## Scope\n\nPayments.\n",
    )
    project.create(
        record_type="composer:component",
        subject="billing",
        payload={"area": "payments", "module_prefixes": ["orchestra/payments"]},
        body="## Responsibility\n\nBilling.\n",
    )
    constraint = project.create(
        record_type="score:standing-constraint",
        subject="stripe-isolation",
        payload={"area": "payments", "rule": "Keep Stripe isolated.", "check": "true"},
        body="## Basis\n\nKeep SDK contained.\n",
    )
    contract = "- **R1:** Keep Stripe isolated.\n"
    blueprint_rec = project.create(
        record_type="score:blueprint",
        subject="payments-api",
        payload={
            "phase": "payments-api",
            "effort": "core",
            "domain": "general",
            "requirements": ["R1"],
            "standing_constraints": [],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(contract),
        },
        body=f"## Contract\n\n{contract}\n## Implementation Plan\n\n- Build.\n",
    )

    phase_model = current_phase_model("payments-api", project.records())
    assert phase_model is not None
    place = phase_place(phase_model, tmp_path)
    assert place.base == "release"

    runner_paths = phase_changed_paths(tmp_path, phase_model)
    assert runner_paths == ("orchestra/payments/refunds.py",)

    plan = resolve_verification_plan(
        config=_config({}, {}),
        records=project.records(),
        phase=phase_model,
        blueprint=read_blueprint(blueprint_rec),
        changed_paths=runner_paths,
        head=git.head(),
        base=git.text("rev-parse", place.base).strip(),
        scope="phase",
    )
    assert {ob.id: ob for ob in plan.obligations}["inv:stripe-isolation"].verifiers == (
        criterion_id(constraint["id"]),
    )

    outcome = run_standing_constraint_check(
        project=project,
        name="stripe-isolation",
        phase="payments-api",
        cwd=tmp_path,
    )
    assert outcome.exit_code == 0


def test_phase_changed_paths_and_constraint_check_fail_loud_on_unresolved_refs(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    project = make_project(repo)
    (repo / ".git" / "info" / "exclude").write_text(".canon/\n", encoding="utf-8")
    (repo / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]\n',
        encoding="utf-8",
    )
    git = Git(repo)
    git.text("branch", "-M", "main")
    git.text("add", "orchestra.toml")
    git.text("commit", "-qm", "Seed main")

    seed_effort(project, "core", "payments-api")
    initial_phase = [r for r in project.records() if r["record_type"] == "score:phase"][-1]
    base_body = str(initial_phase.get("body", "")).rstrip()
    project.supersede(
        initial_phase["id"],
        record_type="score:phase",
        expected_revision=initial_phase["revision"],
        payload=initial_phase["payload"],
        body=f"{base_body}\n\n## Landing\n\nBase: missing-base\n",
    )
    project.create(
        record_type="score:standing-constraint",
        subject="stripe-isolation",
        payload={"area": "payments", "rule": "Keep Stripe isolated.", "check": "true"},
        body="## Basis\n\nKeep SDK contained.\n",
    )
    phase_model = current_phase_model("payments-api", project.records())
    assert phase_model is not None

    with pytest.raises(RuntimeError, match="missing-base"):
        phase_changed_paths(repo, phase_model)

    bad_base = run_standing_constraint_check(
        project=project,
        name="stripe-isolation",
        phase="payments-api",
        cwd=repo,
    )
    assert bad_base.exit_code == 4
    assert "missing-base" in bad_base.message
    assert "is not pinned" not in bad_base.message

    empty_git = tmp_path / "empty-git"
    empty_git.mkdir()
    Git(empty_git).text("init", "-q")
    with pytest.raises(RuntimeError, match="HEAD does not resolve"):
        phase_changed_paths(empty_git, phase_model)

    missing_head = run_standing_constraint_check(
        project=project,
        name="stripe-isolation",
        phase="payments-api",
        cwd=empty_git,
    )
    assert missing_head.exit_code == 4
    assert "HEAD does not resolve" in missing_head.message

    # Disjoint orphan history: both refs resolve, git merge-base fails.
    git.text("checkout", "--orphan", "unrelated")
    (repo / "orphan.txt").write_text("hi\n", encoding="utf-8")
    git.text("add", "orphan.txt")
    git.text("commit", "-qm", "Orphan commit")
    active_phase = next(
        r
        for r in project.records()
        if r["record_type"] == "score:phase" and r["lifecycle_state"] != "superseded"
    )
    project.supersede(
        active_phase["id"],
        record_type="score:phase",
        expected_revision=active_phase["revision"],
        payload=active_phase["payload"],
        body=f"{base_body}\n\n## Landing\n\nBase: main\n",
    )
    broken_phase = current_phase_model("payments-api", project.records())
    assert broken_phase is not None
    with pytest.raises(RuntimeError, match="git merge-base"):
        phase_changed_paths(repo, broken_phase)

    unrelated_check = run_standing_constraint_check(
        project=project,
        name="stripe-isolation",
        phase="payments-api",
        cwd=repo,
    )
    assert unrelated_check.exit_code == 4
    assert "git merge-base" in unrelated_check.message


def test_phase_subject_on_check_run_does_not_satisfy_unrelated_checks_or_constraints() -> None:
    checks = {
        "ruff-check": CheckSpec(
            id="ruff-check",
            kind="static",
            command="ruff check .",
            dimension="architecture",
            fidelity="static",
            disposition="block",
        ),
        "unit": CheckSpec(
            id="unit",
            kind="dynamic",
            command="pytest",
            dimension="regression",
            fidelity="unit",
            disposition="block",
        ),
        "guard": CheckSpec(
            id="guard",
            kind="static",
            command="pytest tests/guards",
            dimension="invariant",
            fidelity="static",
            disposition="block",
        ),
    }
    levels = {
        "phase": LevelSpec(name="phase", trigger="phase-verify", budget=120, checks=tuple(checks))
    }
    constraint = _record(
        "rec-sc-guard",
        "score:standing-constraint",
        "guard-check",
        {"area": "core", "rule": "Guards pass.", "check": "guard"},
        body="## Basis\n\nGuards stay green.\n",
    )
    passing_ruff = _check_run(
        "rec-run-ruff",
        criterion="ruff-check",
        check="ruff-check",
        subject="payments-api",
        result="pass",
    )
    plan = resolve_verification_plan(
        config=_config(checks, levels),
        records=[constraint, passing_ruff],
        phase=_phase("payments-api"),
        blueprint=_blueprint(
            phase="payments-api",
            domain="general",
            requirements=("R1",),
            standing_constraints=("rec-sc-guard",),
        ),
        changed_paths=["orchestra/a.py"],
        head=HEAD,
        base=BASE,
        scope="phase",
    )

    ids = {ob.id: ob for ob in plan.obligations}
    assert ids["check:ruff-check"].status == "passed"
    assert ids["check:unit"].status == "not-run"
    assert ids["inv:guard-check"].status == "not-run"


def test_base_replay_budget_covers_a_schema_wide_diff() -> None:
    from orchestra.tuner.meta.base_replay import REPLAY_TIMEOUT_SECONDS

    assert REPLAY_TIMEOUT_SECONDS == 840.0

"""Light requirements are verified from passing check-runs, not acceptances."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchestra.canon.backend import open_backend
from orchestra.canon.project import open_store
from orchestra.canon.record import base_record
from orchestra.canon.validation import ValidationError
from orchestra.conductor.verification.requirements import requirement_status
from tests.score.test_analyze import EFFORT, SLUG, Cli, add_check_run, seed_phase


def test_passing_check_run_verifies_a_light_requirement(
    store: Path, cli: Cli, resolved_contract: object
) -> None:
    seed_phase(cli, resolved_contract, ids=("R1",))
    add_check_run(store, cli, "R1", "pass")
    statuses = requirement_status(open_store(store).records(), SLUG, "deadbeef")
    assert statuses["R1"].status == "verified"


def test_failing_check_run_leaves_a_light_requirement_unverified(
    store: Path, cli: Cli, resolved_contract: object
) -> None:
    seed_phase(cli, resolved_contract, ids=("R1", "R2"))
    add_check_run(store, cli, "R1", "pass")
    add_check_run(store, cli, "R2", "fail")
    statuses = requirement_status(open_store(store).records(), SLUG, "deadbeef")
    assert statuses["R1"].status == "verified"
    assert statuses["R2"].status == "unverified"


def test_a_later_pass_verifies_after_an_earlier_fail(
    store: Path, cli: Cli, resolved_contract: object
) -> None:
    seed_phase(cli, resolved_contract, ids=("R1",))
    add_check_run(store, cli, "R1", "fail", earlier=True)
    add_check_run(store, cli, "R1", "pass")
    statuses = requirement_status(open_store(store).records(), SLUG, "deadbeef")
    assert statuses["R1"].status == "verified"


def test_a_later_fail_leaves_a_light_requirement_unverified(
    store: Path, cli: Cli, resolved_contract: object
) -> None:
    seed_phase(cli, resolved_contract, ids=("R1",))
    add_check_run(store, cli, "R1", "pass", earlier=True)
    add_check_run(store, cli, "R1", "fail")
    statuses = requirement_status(open_store(store).records(), SLUG, "deadbeef")
    assert statuses["R1"].status == "unverified"


def test_another_phases_pass_does_not_verify_this_requirement(
    store: Path, cli: Cli, resolved_contract: object
) -> None:
    seed_phase(cli, resolved_contract, ids=("R1",))
    add_check_run(store, cli, "R1", "pass", phase="other-phase")
    statuses = requirement_status(open_store(store).records(), SLUG, "deadbeef")
    assert statuses["R1"].status == "unverified"


def test_a_store_check_run_verifies_a_light_requirement(
    store: Path, cli: Cli, resolved_contract: object
) -> None:
    seed_phase(cli, resolved_contract, ids=("R1",))
    project = open_store(store)
    project.create(
        record_type="tuner:check-run",
        subject=f"{SLUG}-r1",
        payload={
            "criterion_id": "R1",
            "revision": "deadbeef",
            "result": "pass",
            "effort": EFFORT,
            "phase": SLUG,
            "method": "check",
            "signed_by": "",
        },
    )
    statuses = requirement_status(project.records(), SLUG, "deadbeef")
    assert statuses["R1"].status == "verified"


def test_a_check_run_without_a_phase_is_refused(
    store: Path, cli: Cli, resolved_contract: object
) -> None:
    seed_phase(cli, resolved_contract, ids=("R1",))
    project = open_store(store)
    with pytest.raises(ValidationError, match="phase"):
        project.create(
            record_type="tuner:check-run",
            subject=f"{SLUG}-r1",
            payload={
                "criterion_id": "R1",
                "revision": "deadbeef",
                "result": "pass",
                "effort": EFFORT,
                "method": "check",
                "signed_by": "",
            },
        )


def test_blocked_check_run_does_not_verify_a_light_requirement(
    store: Path, cli: Cli, resolved_contract: object
) -> None:
    seed_phase(cli, resolved_contract, ids=("R1",))
    add_check_run(store, cli, "R1", "blocked")
    statuses = requirement_status(open_store(store).records(), SLUG, "deadbeef")
    assert statuses["R1"].status == "unverified"


def test_phaseless_legacy_check_run_still_validates_and_is_ignored(
    store: Path, cli: Cli, resolved_contract: object
) -> None:
    seed_phase(cli, resolved_contract, ids=("R1",))
    project = open_store(store)
    project.create(
        record_type="tuner:check-run",
        subject="legacy-check",
        payload={
            "criterion_id": "acc-1",
            "revision": "deadbeef",
            "result": "pass",
            "effort": EFFORT,
            "method": "check",
            "signed_by": "",
        },
    )
    backend = open_backend(project.store_path)
    legacy = base_record(
        project.schemas().types["tuner:check-run"],
        subject="old-r1-run",
        payload={
            "criterion_id": "R1",
            "revision": "deadbeef",
            "result": "pass",
            "effort": EFFORT,
            "method": "check",
            "signed_by": "",
        },
        record_id=backend.new_id(),
    )
    with backend.transaction():
        stored = backend.create_record(legacy)
        backend.archive_history(stored)

    assert project.validate() == []
    sync_result = cli("schemas", "sync")
    assert sync_result.returncode == 0, sync_result.stdout + sync_result.stderr
    assert json.loads(sync_result.stdout)["errors"] == []
    assert requirement_status(project.records(), SLUG, "deadbeef")["R1"].status == "unverified"

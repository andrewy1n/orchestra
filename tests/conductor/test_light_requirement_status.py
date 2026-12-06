"""Light requirements are verified from passing check-runs, not acceptances."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_analyze import SLUG, Cli, add_check_run, seed_phase

from orchestra.canon.project import open_store
from orchestra.conductor.verification.requirements import requirement_status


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


def test_a_check_run_without_a_phase_is_refused(
    store: Path, cli: Cli, resolved_contract: object
) -> None:
    seed_phase(cli, resolved_contract, ids=("R1",))
    add_check_run(store, cli, "R1", "pass", phase=None)
    with pytest.raises(ValueError, match="has no phase"):
        requirement_status(open_store(store).records(), SLUG, "deadbeef")


def test_blocked_check_run_does_not_verify_a_light_requirement(
    store: Path, cli: Cli, resolved_contract: object
) -> None:
    seed_phase(cli, resolved_contract, ids=("R1",))
    add_check_run(store, cli, "R1", "blocked")
    statuses = requirement_status(open_store(store).records(), SLUG, "deadbeef")
    assert statuses["R1"].status == "unverified"

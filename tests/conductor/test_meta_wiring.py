from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest
from canon_support import create
from test_gate_and_draft_land import (
    EFFORT,
    PHASE,
    POLICY,
    SURFACE,
    _render,
    _seed_blueprint_phase,
)
from test_verification_plan import (
    BASE,
    HEAD,
    _blueprint,
    _check_run,
    _phase,
)

from orchestra.canon.extensions import list_plugins, resolve_plugin
from orchestra.canon.project import Project
from orchestra.conductor.verification.check_run_detail import plugin_body_lines
from orchestra.conductor.verification.plan import VerificationPlan, resolve_verification_plan
from orchestra.conductor.verification.review.review_brief import build_review_brief
from orchestra.config.project_config import (
    ProjectConfig,
    effective_disposition,
    load_project_config,
)
from orchestra.tuner.plugins.api import BuiltinPlugin, registered_plugin_ids

REPO_ROOT = Path(__file__).resolve().parents[2]
META_DISPOSITIONS = {
    "meta-trust-surface": "block",
    "meta-test-churn": "surface",
    "meta-base-replay": "advise",
    "meta-diff-coverage": "advise",
    "meta-sensitivity": "advise",
}
PHASE_META = {"meta-trust-surface", "meta-test-churn"}
META_KINDS = {
    "meta-trust-surface": ("static", "static"),
    "meta-test-churn": ("static", "static"),
    "meta-base-replay": ("dynamic", "unit"),
    "meta-diff-coverage": ("dynamic", "unit"),
    "meta-sensitivity": ("dynamic", "unit"),
}


def _repo_config() -> ProjectConfig:
    return load_project_config(REPO_ROOT)


def test_all_five_meta_plugins_are_registered_under_tuner_verify() -> None:
    assert set(META_DISPOSITIONS) <= set(registered_plugin_ids())


@pytest.mark.parametrize("plugin_id", sorted(META_DISPOSITIONS))
def test_registered_meta_plugin_loads_as_a_builtin_and_accepts_the_repo_config(
    plugin_id: str,
) -> None:
    factory = resolve_plugin("tuner.verify", plugin_id).load()
    assert callable(factory)
    plugin = factory()

    assert isinstance(plugin, BuiltinPlugin)
    plugin.validate_config(_repo_config())


def test_meta_diff_coverage_config_shape_accepts_a_coverage_json_string_only() -> None:
    shapes = {
        item.plugin_id: item.config_shape
        for item in list_plugins("tuner.verify")
        if item.plugin_id in META_DISPOSITIONS
    }

    assert shapes["meta-diff-coverage"]["properties"] == {"coverage_json": {"type": "string"}}
    assert "required" not in shapes["meta-diff-coverage"]
    assert all(shape["type"] == "object" for shape in shapes.values())


def test_repo_orchestra_toml_declares_the_meta_checks_with_calibrated_dispositions() -> None:
    config = _repo_config()
    phase = config.levels["phase"]

    for check_id, disposition in META_DISPOSITIONS.items():
        check = config.checks[check_id]
        assert check.plugin == check_id
        assert check.command is None
        assert check.dimension == "meta"
        assert (check.kind, check.fidelity) == META_KINDS[check_id]
        assert effective_disposition(check, phase) == disposition
        assert (check_id in phase.checks) == (check_id in PHASE_META)


def _plan(
    config: ProjectConfig, runs: Sequence[tuple[str, str]], kind: str = "deliver"
) -> VerificationPlan:
    records = [
        _check_run(f"rec-run-{check_id}", criterion=check_id, check=check_id, result=result)
        for check_id, result in runs
    ]
    return resolve_verification_plan(
        config=config,
        records=records,
        phase=_phase(),
        blueprint=_blueprint(domain="general", requirements=("R1",)),
        changed_paths=["orchestra/example.py"],
        head=HEAD,
        base=BASE,
        scope="phase",
        kind=kind,
    )


def test_verification_plan_lists_each_phase_meta_check_with_its_disposition_and_status() -> None:
    plan = _plan(
        _repo_config(),
        [
            ("meta-trust-surface", "pass"),
            ("meta-test-churn", "fail"),
        ],
    )

    by_id = {ob.id: ob for ob in plan.obligations}

    assert {
        check_id: (by_id[f"check:{check_id}"].disposition, by_id[f"check:{check_id}"].status)
        for check_id in PHASE_META
    } == {
        "meta-trust-surface": ("block", "passed"),
        "meta-test-churn": ("surface", "failed"),
    }
    assert all(by_id[f"check:{check_id}"].dimension == "meta" for check_id in PHASE_META)
    assert not {f"check:{check_id}" for check_id in META_DISPOSITIONS.keys() - PHASE_META} & set(
        by_id
    )


def _config_with_base_replay() -> ProjectConfig:
    config = _repo_config()
    phase = config.levels["phase"]
    bound = replace(phase, checks=(*phase.checks, "meta-base-replay"))
    return replace(config, levels={**config.levels, "phase": bound})


def test_a_failed_base_replay_stays_advisory_on_a_repair_phase() -> None:
    plan = _plan(_config_with_base_replay(), [("meta-base-replay", "fail")], kind="repair")

    obligation = next(ob for ob in plan.obligations if ob.id == "check:meta-base-replay")

    assert obligation.disposition == "advise"
    assert obligation.status == "failed"


def test_a_failed_base_replay_stays_advisory_on_a_deliver_phase() -> None:
    plan = _plan(_config_with_base_replay(), [("meta-base-replay", "fail")], kind="deliver")

    obligation = next(ob for ob in plan.obligations if ob.id == "check:meta-base-replay")

    assert obligation.disposition == "advise"


CHURN_BODY = json.dumps(
    {
        "plugin": "meta-test-churn",
        "summary": "2 deleted test(s), 1 new skip(s)",
        "deleted_tests": ["tests/test_a.py::test_one", "tests/test_a.py::test_two"],
        "new_skips": ["tests/test_b.py:9"],
        "no_assert_tests": [],
    }
)
META_POLICY = (
    POLICY
    + """
[checks.meta-test-churn]
kind = "static"
dimension = "meta"
fidelity = "static"
disposition = "surface"
plugin = "meta-test-churn"

[checks.meta-trust-surface]
kind = "static"
dimension = "meta"
fidelity = "static"
disposition = "block"
plugin = "meta-trust-surface"

[levels.meta]
trigger = "phase-verify"
budget = 60
checks = ["meta-test-churn", "meta-trust-surface"]
"""
)


def _meta_run(project: Project, check_id: str, head: str, result: str, body: str) -> None:
    create(
        project,
        "tuner:check-run",
        f"{PHASE}-{check_id}",
        {
            "phase": "p",
            "criterion_id": f"{PHASE}-{check_id}",
            "check": check_id,
            "revision": head,
            "result": result,
            "effort": EFFORT,
            "method": "check",
            "signed_by": "",
            "runner": "orchestra",
        },
        body,
    )


def _brief(project: Project, worktree: Path) -> str:
    brief = build_review_brief(
        project,
        worktree,
        base="main",
        phase_head="HEAD",
        phase=PHASE,
        architecture_context=lambda _r, _p: ("", frozenset()),
    )
    return brief.split("## Verification Plan Summary", 1)[1].split("## Phase diff", 1)[0]


def test_proof_packet_surface_shows_summary_counts_and_items_of_a_surfaced_meta_check(
    tmp_path: Path,
) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path, policy=META_POLICY)
    _meta_run(project, "meta-test-churn", head, "fail", CHURN_BODY)

    surface = _render(project, worktree, head)[SURFACE]

    assert "- **Meta-verification gap:** `check:meta-test-churn` failed" in surface
    assert "  2 deleted test(s), 1 new skip(s)" in surface
    assert "  deleted_tests (2):" in surface
    assert "  - tests/test_a.py::test_two" in surface
    assert "  - tests/test_b.py:9" in surface


def test_proof_packet_shows_a_blocking_meta_check_that_did_not_pass(tmp_path: Path) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path, policy=META_POLICY)
    body = json.dumps({"summary": "1 unruled suppression(s)", "unruled_suppressions": ["a.py:3"]})
    _meta_run(project, "meta-trust-surface", head, "fail", body)

    surface = _render(project, worktree, head)[SURFACE]

    assert "`check:meta-trust-surface` failed" in surface
    assert "  - a.py:3" in surface


def test_proof_packet_keeps_the_gap_line_when_the_meta_check_body_is_not_json(
    tmp_path: Path,
) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path, policy=META_POLICY)
    _meta_run(project, "meta-test-churn", head, "fail", "Traceback: plugin exploded")

    surface = _render(project, worktree, head)[SURFACE]

    assert "`check:meta-test-churn` failed" in surface
    assert "Traceback" not in surface


ADVISORY_POLICY = (
    POLICY
    + """
[checks.meta-base-replay]
kind = "dynamic"
dimension = "meta"
fidelity = "unit"
disposition = "advise"
plugin = "meta-base-replay"

[checks.meta-diff-coverage]
kind = "dynamic"
dimension = "meta"
fidelity = "unit"
disposition = "advise"
plugin = "meta-diff-coverage"

[levels.meta]
trigger = "phase-verify"
budget = 60
checks = ["meta-base-replay", "meta-diff-coverage"]
"""
)
REPLAY_BODY = json.dumps(
    {
        "plugin": "meta-base-replay",
        "summary": "1 test(s) passed on base",
        "passed_on_base": ["tests/test_a.py::test_one"],
    }
)


def test_proof_packet_advisory_shows_a_failed_advisory_meta_check(tmp_path: Path) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path, policy=ADVISORY_POLICY)
    _meta_run(project, "meta-base-replay", head, "fail", REPLAY_BODY)

    advisory = _render(project, worktree, head)["Advisory"]

    assert "`check:meta-base-replay` failed" in advisory
    assert "  1 test(s) passed on base" in advisory
    assert "  passed_on_base (1):" in advisory
    assert "  - tests/test_a.py::test_one" in advisory


def test_proof_packet_keeps_each_advisory_detail_under_its_own_check(tmp_path: Path) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path, policy=ADVISORY_POLICY)
    _meta_run(project, "meta-base-replay", head, "fail", REPLAY_BODY)
    _meta_run(
        project,
        "meta-diff-coverage",
        head,
        "fail",
        json.dumps({"summary": "1 uncovered line", "uncovered": ["app.py:3"]}),
    )

    lines = _render(project, worktree, head)["Advisory"].splitlines()
    replay = next(index for index, line in enumerate(lines) if "`check:meta-base-replay`" in line)
    coverage = next(
        index for index, line in enumerate(lines) if "`check:meta-diff-coverage`" in line
    )

    assert lines[replay + 1].startswith("  ")
    assert "passed_on_base" in "\n".join(lines[replay + 1 : coverage])
    assert "uncovered" not in "\n".join(lines[replay + 1 : coverage])
    assert any("uncovered" in line for line in lines[coverage + 1 :])


def test_reviewer_brief_signals_show_a_failed_advisory_meta_check(tmp_path: Path) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path, policy=ADVISORY_POLICY)
    _meta_run(project, "meta-base-replay", head, "fail", REPLAY_BODY)

    signals = _brief(project, worktree).split("Audit closely:", 1)[1]

    assert "- `check:meta-base-replay` failed" in signals
    assert "  1 test(s) passed on base" in signals
    assert "  - tests/test_a.py::test_one" in signals


def test_reviewer_brief_signals_show_summary_counts_and_items_of_a_surfaced_meta_check(
    tmp_path: Path,
) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path, policy=META_POLICY)
    _meta_run(project, "meta-test-churn", head, "fail", CHURN_BODY)

    signals = _brief(project, worktree).split("Audit closely:", 1)[1]

    assert "- `check:meta-test-churn` failed" in signals
    assert "  2 deleted test(s), 1 new skip(s)" in signals
    assert "  deleted_tests (2):" in signals
    assert "  - tests/test_a.py::test_one" in signals


def test_reviewer_brief_does_not_crash_on_a_non_json_meta_check_body(tmp_path: Path) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path, policy=META_POLICY)
    _meta_run(project, "meta-test-churn", head, "fail", "not json at all")

    signals = _brief(project, worktree).split("Audit closely:", 1)[1]

    assert "- `check:meta-test-churn` failed" in signals
    assert "not json" not in signals


def test_plugin_body_lines_cap_the_detail_at_ten_lines_and_point_at_the_check_run_body() -> None:
    body = json.dumps({"summary": "many", "items": [f"f{n}.py:1" for n in range(30)]})

    lines = plugin_body_lines(body)

    assert len(lines) == 10
    assert lines[:3] == ("many", "items (30):", "- f0.py:1")
    assert lines[-1] == "... 23 more lines in the check-run body"


@pytest.mark.parametrize("body", ["", "plain text", "[1, 2]", '"x"', "{broken", "null"])
def test_plugin_body_lines_are_empty_when_the_body_is_not_a_plugin_object(body: str) -> None:
    assert plugin_body_lines(body) == ()


def test_plugin_body_lines_render_non_string_items_as_sorted_json() -> None:
    body = json.dumps({"summary": "s", "survivors": [{"line": 3, "file": "a.py"}]})

    assert plugin_body_lines(body) == ("s", "survivors (1):", '- {"file": "a.py", "line": 3}')

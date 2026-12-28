"""Pin the exit code and output shape of every `orchestra` and `canon` verb."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import pytest
from quarantine_support import temporary_key, trust

from orchestra.canon.project import open_store
from orchestra.conductor.verification.levels import quarantine
from orchestra.stage.deliver import job, queue_job, queue_store
from orchestra.tools import pinned_code
from tests.interfaces.interfaces_support import (
    fake_claude,
    invoke,
    prove_requirement,
    seed_signed_bundle,
    seed_tune_runs,
)

NO_STORE = "No artifact store for"
STORE_NOT_READY = "store_not_ready"
NO_CONFIG = "required project config is missing"
ARGS_REQUIRED = "the following arguments are required"
EVIDENCE = json.dumps(
    {"subject": "a", "kind": "deliver", "result": "pass", "verdict": "pass", "evidence": "ran"}
)
BASE_CONFIG = (
    "orchestra.toml",
    '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n',
)
LEVELS_CONFIG = (
    "orchestra.toml",
    BASE_CONFIG[1]
    + '\n[checks.ok]\nkind = "static"\ncommand = "true"\ngate = "block"\n\n'
    + '[checks.review]\nkind = "review"\nplugin = "review"\ngate = "advise"\n\n'
    + '[levels.phase]\ntrigger = "phase-verify"\nbudget = 60\nchecks = ["ok", "review"]\n',
)
COMMIT_CONFIG = (
    ("git", "-C", "{root}", "add", "orchestra.toml"),
    ("git", "-C", "{root}", "commit", "-qm", "config"),
)
REPAIR_FAILURES = (
    "failures.json",
    json.dumps(
        [
            {
                "fingerprint": "pytest::test_a",
                "summary": "test_a failed",
                "files": ["src/a.py"],
                "requirements": ["R1"],
            }
        ]
    ),
)
LEVELS_REVISION = ("--revision", "rev1")
LEVELS_RUN_DIR = ".suite/levels/finished"
LEVELS_REQUEST = (
    f"{LEVELS_RUN_DIR}/request.json",
    '{"run_id": "finished", "root": ".", "trigger": "phase-verify", "revision": "rev1"}',
)
LEVELS_RESULT = (
    f"{LEVELS_RUN_DIR}/result.json",
    '{"run_id": "finished", "reason": "completed", "duration_s": 0.1, "levels": [], '
    '"results": [{"check_id": "ok", "status": "pass", "gate": "block", "levels": ["phase"], '
    '"exit_code": 0, "duration_s": 0.1, "timed_out": false}]}',
)
LEVELS_BLOCKING_REVIEW_CONFIG = (
    "orchestra.toml",
    BASE_CONFIG[1]
    + '\n[checks.ok]\nkind = "static"\ncommand = "true"\ngate = "block"\n\n'
    + '[checks.review]\nkind = "review"\nplugin = "review"\ngate = "block"\n\n'
    + '[levels.phase]\ntrigger = "phase-verify"\nbudget = 60\nchecks = ["ok", "review"]\n',
)
LEVELS_AWAITING_RESULT = (
    f"{LEVELS_RUN_DIR}/result.json",
    '{"run_id": "finished", "reason": "completed", "duration_s": 0.1, "levels": [], '
    '"results": ['
    '{"check_id": "ok", "status": "pass", "gate": "block", "levels": ["phase"], '
    '"exit_code": 0, "duration_s": 0.1, "timed_out": false}, '
    '{"check_id": "review", "status": "awaiting-input", "gate": "block", "levels": ["phase"], '
    '"exit_code": null, "duration_s": 0.0, "timed_out": false, "reason": ""}]}',
)
LEVELS_FAILED_RESULT = (
    f"{LEVELS_RUN_DIR}/result.json",
    '{"run_id": "finished", "reason": "completed", "duration_s": 0.1, "levels": [], '
    '"results": [{"check_id": "ok", "status": "fail", "gate": "block", "levels": ["phase"], '
    '"exit_code": 1, "duration_s": 0.1, "timed_out": false}]}',
)
LEVELS_REVIEW_INPUT = (
    "review-output.txt",
    "verdict: PASS\nfindings: []\nintegration:\n  interfaces: levels cli\n"
    "  assumptions: none\n  invariants: parent writes records\n  conflicts:\n",
)
FAKE_GH = (
    "bin/gh",
    '#!/bin/sh\nif [ "$1" = "--version" ]; then echo "gh version 2.60.0"; exit 0; fi\n'
    'echo "{\\"state\\":\\"MERGED\\",\\"headRefOid\\":\\"$(git rev-parse phase/p1)\\"}"\n',
)
FAKE_GH_LAND = (
    "bin/gh",
    """#!/bin/sh
HEAD=$(git rev-parse HEAD)
case "$*" in
  "--version") echo "gh version 2.60.0";;
  "pr list"*) echo '[]';;
  "pr create"*) echo "https://github.com/o/r/pull/7";;
  "pr view https"*) echo '{"number":7,"url":"https://github.com/o/r/pull/7"}';;
  "pr view 7 --json headRefOid") echo "{\\"headRefOid\\":\\"$HEAD\\"}";;
  "pr checks"*) echo '[{"name":"CI","state":"SUCCESS","bucket":"pass"}]';;
  *graphql*) echo "{\\"data\\":{\\"repository\\":{\\"pullRequest\\":{\\"state\\":\\"OPEN\\",\\"headRefOid\\":\\"$HEAD\\",\\"baseRefName\\":\\"main\\",\\"potentialMergeCommit\\":null,\\"baseRef\\":{\\"branchProtectionRule\\":{\\"requiresStatusChecks\\":true,\\"requiredStatusChecks\\":[{\\"context\\":\\"CI\\",\\"app\\":null}]}}}}}}";;
  *check-runs*) echo "[{\\"check_runs\\":[{\\"name\\":\\"CI\\",\\"head_sha\\":\\"$HEAD\\",\\"status\\":\\"completed\\",\\"conclusion\\":\\"success\\",\\"app\\":{\\"id\\":1},\\"html_url\\":\\"https://github.com/o/r/runs/1\\"}]}]";;
  *status*) echo '[{"statuses":[]}]';;
  *rules*) echo '[[]]';;
  *) echo "unexpected gh $*" >&2; exit 1;;
esac
""",
)
FAKE_GH_ENV = (("PATH", "{root}/bin:{path}"),)
LANDING = (
    "canon",
    "create",
    "--type",
    "conductor:landing",
    "--subject",
    "p1",
    "--payload",
    json.dumps(
        {
            "phase": "p1",
            "effort": "alpha",
            "number": 7,
            "url": "https://github.com/o/r/pull/7",
            "head_sha": "a" * 40,
            "result": "success",
        }
    ),
)
OBSERVATION = (
    "canon",
    "create",
    "--type",
    "tuner:evidence-observation",
    "--subject",
    "obs",
    "--payload",
    json.dumps(
        {"technique": "t", "base_rev": "b", "head_rev": "h", "result": "pass", "claim_ids": ["C"]}
    ),
)
BIND = (
    "verify",
    "bind",
    "--observation",
    "{id:tuner:evidence-observation:obs}",
    "--claim",
    "C",
    "--base",
    "b",
    "--head",
    "h",
)

Out = str | tuple[str, ...] | None


@dataclass(frozen=True)
class Case:
    name: str
    tool: str
    argv: tuple[str, ...]
    world: str
    code: int
    out: Out
    err: str
    before: tuple[tuple[str, ...], ...]
    files: tuple[tuple[str, str], ...]
    stdin: str
    env: tuple[tuple[str, str], ...]


def orchestra(
    name: str,
    world: str,
    code: int,
    *argv: str,
    out: Out = None,
    err: str = "",
    before: tuple[tuple[str, ...], ...] = (),
    files: tuple[tuple[str, str], ...] = (),
    stdin: str = "",
    env: tuple[tuple[str, str], ...] = (),
) -> Case:
    return Case(name, "orchestra", argv, world, code, out, err, before, files, stdin, env)


def canon(
    name: str,
    world: str,
    code: int,
    *argv: str,
    out: Out = None,
    err: str = "",
    before: tuple[tuple[str, ...], ...] = (),
    files: tuple[tuple[str, str], ...] = (),
    stdin: str = "",
    env: tuple[tuple[str, str], ...] = (),
) -> Case:
    return Case(name, "canon", argv, world, code, out, err, before, files, stdin, env)


CONDUCTOR_SUITE_GATE = [
    orchestra(
        "blueprint_check_refusal",
        "shared",
        1,
        "blueprint",
        "check",
        "--phase",
        "p1",
        out="p1: blueprint: no active score:blueprint",
    ),
    orchestra(
        "blueprint_check_unknown_phase",
        "shared",
        2,
        "blueprint",
        "check",
        "--phase",
        "nope",
        err="phase 'nope' not found",
    ),
    orchestra("gate_refusal", "shared", 1, "gate", "p1", out="p1: missing work-items-done"),
    orchestra("gate_unknown_phase", "shared", 2, "gate", "nope", err="phase 'nope' not found"),
    orchestra("gate_no_store", "bare", 2, "gate", "p1", err=NO_STORE),
    orchestra(
        "review_brief_success",
        "shared",
        0,
        "review-brief",
        "--phase",
        "p1",
        "--phase-head",
        "HEAD",
        "--out",
        "{root}/review.md",
        out="{root}/review.md",
    ),
    orchestra(
        "review_brief_no_store",
        "bare",
        2,
        "review-brief",
        "--phase",
        "p1",
        err=NO_STORE,
        files=(
            (
                "orchestra.toml",
                '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n',
            ),
        ),
    ),
    orchestra(
        "repair_brief_success",
        "shared",
        0,
        "repair-brief",
        "--phase",
        "p1",
        "--out",
        "{root}/repair.md",
        out="{root}/repair.md",
    ),
    orchestra(
        "repair_brief_no_store",
        "bare",
        2,
        "repair-brief",
        "--phase",
        "p1",
        err=NO_STORE,
    ),
    orchestra(
        "repair_plan_success",
        "fresh",
        0,
        "repair",
        "plan",
        "--phase",
        "p1",
        "--failures-file",
        "{root}/failures.json",
        "--json",
        files=(REPAIR_FAILURES,),
        out=(
            "phase",
            "round",
            "tripped",
            "outcome",
            "reason",
            "failure_fingerprints",
            "lanes",
        ),
    ),
    orchestra(
        "repair_start_success",
        "fresh",
        0,
        "repair",
        "start",
        "--phase",
        "p1",
        "--failures-file",
        "{root}/failures.json",
        "--json",
        files=(REPAIR_FAILURES,),
        out=(
            "phase",
            "round",
            "base_revision",
            "tripped",
            "outcome",
            "reason",
            "lanes",
        ),
    ),
]

CONDUCTOR_WAVE_TASK = [
    orchestra(
        "wave_start_success",
        "fresh",
        0,
        "wave",
        "start",
        "p1",
        out="## a (inline) {root}/.worktrees/p1--a",
    ),
    orchestra("wave_start_json_success", "fresh", 0, "wave", "start", "p1", "--json", out=()),
    orchestra("wave_start_refusal", "wave", 2, "wave", "start", "p1", err="no ready work-item"),
    orchestra("wave_start_no_store", "bare", 2, "wave", "start", "p1", err=NO_STORE),
    orchestra(
        "wave_end_success", "wave", 0, "wave", "end", "p1", out="skipped a: task is not closed"
    ),
    orchestra("wave_end_no_store", "bare", 2, "wave", "end", "p1", err=NO_STORE),
    orchestra(
        "wave_resolve_without_a_question",
        "wave",
        0,
        "wave",
        "resolve",
        "p1",
        "a",
        out="resolved a: merge commit ",
    ),
    orchestra("wave_resolve_no_store", "bare", 2, "wave", "resolve", "p1", "a", err=NO_STORE),
    orchestra("task_land_schema", "bare", 0, "task", "land", "--schema", out=()),
    orchestra(
        "task_land_success",
        "wave",
        0,
        "task",
        "land",
        "a",
        "--evidence",
        "{root}/evidence.json",
        "--json",
        files=(("evidence.json", EVIDENCE),),
        out=(),
    ),
    orchestra(
        "task_land_missing_evidence",
        "wave",
        2,
        "task",
        "land",
        "a",
        err="a task and --evidence are required",
    ),
    orchestra(
        "task_land_unreadable_evidence",
        "wave",
        2,
        "task",
        "land",
        "a",
        "--evidence",
        "{root}/none.json",
        err="cannot read evidence",
    ),
]

CONDUCTOR_LAND_CLOSE = [
    orchestra(
        "land_gate_refusal",
        "shared",
        5,
        "land",
        "--phase",
        "p1",
        err="missing work-items-done",
    ),
    orchestra(
        "land_unknown_phase", "shared", 2, "land", "--phase", "nope", err="phase 'nope' not found"
    ),
    orchestra("land_no_config", "bare", 2, "land", "--phase", "p1", err=NO_CONFIG),
    orchestra("land_missing_phase", "shared", 2, "land", err=ARGS_REQUIRED),
    orchestra("close_all_success", "shared", 0, "close", "--all", out=()),
    orchestra(
        "close_no_landing",
        "shared",
        2,
        "close",
        "--phase",
        "p1",
        err="no landing record for phase 'p1'",
    ),
    orchestra(
        "close_needs_one_selector",
        "shared",
        2,
        "close",
        err="pass exactly one of --phase and --all",
    ),
    orchestra("close_no_store", "bare", 2, "close", "--phase", "p1", err=NO_STORE),
]

CONDUCTOR_WORKFLOW = [
    orchestra(
        "workflow_brief_success", "bare", 0, "workflow", "brief", "--skill", "init", out="# "
    ),
    orchestra(
        "workflow_brief_missing_skill",
        "shared",
        2,
        "workflow",
        "brief",
        err="the following arguments are required: --skill",
    ),
    orchestra(
        "workflow_brief_unknown_skill",
        "shared",
        2,
        "workflow",
        "brief",
        "--skill",
        "spec",
        err="unknown skill",
    ),
]

VIEWS = [
    orchestra("handoff_success", "shared", 0, "handoff", out="# Project Handoff\n"),
    orchestra("handoff_no_store", "bare", 2, "handoff", err=STORE_NOT_READY),
    orchestra("view_plan_success", "shared", 0, "view", "plan", out="# Project Plan\n"),
    orchestra("view_status_success", "shared", 0, "view", "status", out="# Project Status\n"),
    orchestra(
        "view_verification_success",
        "shared",
        0,
        "view",
        "verification",
        out="# Project Verification\n",
    ),
    orchestra("view_roadmap_success", "shared", 0, "view", "roadmap", out="# Project Roadmap\n"),
    orchestra("view_no_store", "bare", 2, "view", "plan", err=STORE_NOT_READY),
    orchestra("view_unknown_name", "shared", 2, "view", "nope", err="invalid choice"),
    orchestra("brief_success", "shared", 0, "brief", "a", out="# Brief: a\n"),
    orchestra(
        "brief_unknown_item",
        "shared",
        1,
        "brief",
        "nope",
        err="no work item found for subject 'nope'",
    ),
    orchestra("brief_no_store", "bare", 2, "brief", "a", err=STORE_NOT_READY),
    orchestra(
        "status_success", "shared", 0, "status", out="alpha: running 0, ready 1, needs-you 0\n"
    ),
    orchestra("status_count_success", "shared", 0, "status", "--count", out="0\n"),
    orchestra("status_no_store", "bare", 2, "status", err=STORE_NOT_READY),
]

LIGHT_COMPONENTS = [
    orchestra(
        "hook_start_cursor_success", "shared", 0, "hook-start", "--cursor", stdin="{}", out=()
    ),
    orchestra("hook_start_no_store", "bare", 0, "hook-start", "--cursor", stdin="{}", out=None),
    orchestra(
        "hook_start_invalid_input", "shared", 2, "hook-start", "--claude", err="invalid hook input"
    ),
    orchestra(
        "hook_stop_cursor_success", "shared", 0, "hook-stop", "--cursor", stdin="{}", out="{}\n"
    ),
    orchestra(
        "hook_stop_invalid_input", "shared", 2, "hook-stop", "--claude", err="invalid hook input"
    ),
    orchestra(
        "hook_edit_no_config",
        "bare",
        0,
        "hook-edit",
        "--opencode",
        stdin='{"cwd": "{root}", "file": "a.py"}',
        out=None,
    ),
    orchestra(
        "hook_edit_invalid_input", "shared", 0, "hook-edit", "--claude", out=("hookSpecificOutput",)
    ),
    orchestra(
        "plugins_list_table_success",
        "bare",
        0,
        "plugins",
        "list",
        out="scope\tid\tapi\tdistribution\tversion\ttarget\n",
    ),
    orchestra(
        "plugins_list_json_success", "bare", 0, "plugins", "list", "--format", "json", out="[{"
    ),
    orchestra(
        "plugins_list_unknown_scope",
        "bare",
        2,
        "plugins",
        "list",
        "--scope",
        "nope",
        err="invalid choice",
    ),
    orchestra("metrics_phases_success", "shared", 0, "metrics", "phases", "--json", out="[]\n"),
    orchestra("metrics_phases_no_store", "bare", 2, "metrics", "phases", err=NO_STORE),
    orchestra(
        "metrics_compare_unknown_boundary",
        "shared",
        1,
        "metrics",
        "compare",
        "p1",
        err="no done phase named p1",
    ),
    orchestra(
        "metrics_repairs_missing_since", "shared", 2, "metrics", "repairs", err=ARGS_REQUIRED
    ),
    orchestra("artifact_list", "fresh", 0, "artifact", "list", out="["),
    orchestra(
        "artifact_history",
        "fresh",
        0,
        "artifact",
        "history",
        "sketch",
        out="[",
        files=(("sketch.md", "# Sketch"),),
        before=(("artifact", "publish", "sketch", "sketch.md"),),
    ),
    orchestra(
        "artifact_export",
        "fresh",
        0,
        "artifact",
        "export",
        "layout",
        "-o",
        "output.md",
        files=(("layout.md", "# Layout"),),
        before=(("artifact", "publish", "layout", "layout.md"),),
    ),
    orchestra(
        "effort_autonomy_success",
        "fresh",
        0,
        "effort",
        "autonomy",
        "alpha",
        "gated",
        out="alpha: autonomy gated\n",
    ),
    orchestra(
        "effort_autonomy_json_success",
        "fresh",
        0,
        "effort",
        "autonomy",
        "alpha",
        "gated",
        "--json",
        out=(),
    ),
    orchestra(
        "effort_autonomy_migrate_dry_run",
        "shared",
        0,
        "effort",
        "autonomy",
        "--migrate",
        out="dry run; pass --apply to write\n",
    ),
    orchestra(
        "effort_autonomy_unknown_effort",
        "shared",
        2,
        "effort",
        "autonomy",
        "nope",
        "gated",
        err="unknown effort 'nope'",
    ),
    orchestra(
        "effort_autonomy_bad_level",
        "shared",
        2,
        "effort",
        "autonomy",
        "alpha",
        "bogus",
        err="autonomy must be one of",
    ),
    orchestra(
        "effort_autonomy_missing_level",
        "shared",
        2,
        "effort",
        "autonomy",
        "alpha",
        err="an effort and a level are required",
    ),
    orchestra(
        "effort_autonomy_no_store", "bare", 2, "effort", "autonomy", "alpha", "gated", err=NO_STORE
    ),
    orchestra("idea_success", "fresh", 0, "idea", "A thing", "--kind", "deliver", out="a-thing\n"),
    orchestra(
        "idea_unknown_area",
        "fresh",
        1,
        "idea",
        "Zed",
        "--kind",
        "deliver",
        "--area",
        "nope",
        err="no composer:area record with subject 'nope'",
    ),
    orchestra("idea_no_store", "bare", 2, "idea", "A thing", "--kind", "deliver", err=NO_STORE),
    orchestra(
        "place_unknown_area",
        "shared",
        1,
        "place",
        "alpha",
        "nope",
        err="composer:area 'nope' does not exist",
    ),
    orchestra("place_no_store", "bare", 2, "place", "alpha", "nope", err=NO_STORE),
    orchestra("metrics_compare_no_store", "bare", 2, "metrics", "compare", "p1", err=NO_STORE),
    orchestra(
        "idea_missing_body_file",
        "fresh",
        1,
        "idea",
        "B thing",
        "--kind",
        "deliver",
        "--body-file",
        "{root}/missing.md",
        err="No such file",
    ),
    orchestra("sessions_report_empty_root", "shared", 0, "sessions", "report", "{root}/none"),
    orchestra(
        "sessions_report_records_empty_root",
        "shared",
        0,
        "sessions",
        "report",
        "--records",
        "{root}/none",
    ),
    orchestra(
        "sessions_aggregate_success",
        "shared",
        0,
        "sessions",
        "aggregate",
        "{root}/report.jsonl",
        files=(("report.jsonl", ""),),
        out=(),
    ),
    orchestra(
        "sessions_aggregate_missing_file",
        "shared",
        2,
        "sessions",
        "aggregate",
        "{root}/absent.jsonl",
        err="No such file",
    ),
]

TUNER_CANON_STAGE = [
    orchestra(
        "verify_runner_template_success",
        "bare",
        0,
        "verify",
        "runner-template",
        "unit",
        out='["python3"',
    ),
    orchestra(
        "verify_runner_template_unknown_kind",
        "bare",
        2,
        "verify",
        "runner-template",
        "pytest",
        err="invalid choice",
    ),
    orchestra(
        "verify_verdict_missing_manifest",
        "shared",
        2,
        "verify",
        "verdict",
        "--at",
        "HEAD",
        "X",
        err="missing .tuner/manifest.json",
    ),
    orchestra(
        "verify_verdict_not_a_repo",
        "bare",
        2,
        "verify",
        "verdict",
        "--at",
        "HEAD",
        "X",
        err="not a git repository",
    ),
    orchestra(
        "verify_freeze_missing_manifest",
        "shared",
        2,
        "verify",
        "freeze",
        err="missing .tuner/manifest.json",
    ),
    orchestra(
        "verify_lint_claims_missing_manifest",
        "shared",
        2,
        "verify",
        "lint",
        "claims",
        err="manifest.json",
    ),
    orchestra(
        "verify_lint_no_assert_flags_file",
        "shared",
        1,
        "verify",
        "lint",
        "no-assert",
        "{root}/base.txt",
        out="{root}/base.txt\n",
    ),
    orchestra(
        "verify_lint_no_assert_missing_path",
        "shared",
        2,
        "verify",
        "lint",
        "no-assert",
        err=ARGS_REQUIRED,
    ),
    orchestra("verify_trail_success", "shared", 0, "verify", "trail", out="[]\n"),
    orchestra("verify_trail_no_store", "bare", 2, "verify", "trail", err=NO_STORE),
    orchestra(
        "verify_recheck_no_binding",
        "shared",
        1,
        "verify",
        "recheck",
        "--claim",
        "X",
        err="no active binding for X",
    ),
    orchestra(
        "verify_recheck_no_store", "bare", 2, "verify", "recheck", "--claim", "X", err=NO_STORE
    ),
    orchestra(
        "verify_unbind_unknown",
        "shared",
        1,
        "verify",
        "unbind",
        "--id",
        "x",
        err="unsafe record id 'x'",
    ),
    orchestra("verify_bind_missing_args", "shared", 2, "verify", "bind", err=ARGS_REQUIRED),
    orchestra(
        "verify_ingest_missing_args",
        "shared",
        2,
        "verify",
        "ingest",
        err="one of the arguments --bundle --commit is required",
    ),
    orchestra(
        "verify_ingest_refused",
        "shared",
        1,
        "verify",
        "ingest",
        "--bundle",
        "{root}/refused-bundle.json",
        files=(("refused-bundle.json", "[]"),),
        err="orchestra verify ingest: bundle refused",
    ),
    orchestra(
        "verify_ingest_no_store",
        "bare",
        2,
        "verify",
        "ingest",
        "--bundle",
        "x",
        err=NO_STORE,
    ),
    orchestra(
        "verify_attest_verify_missing_args",
        "shared",
        2,
        "verify",
        "attest",
        "verify",
        err=ARGS_REQUIRED,
    ),
    orchestra("verify_audit_missing_args", "shared", 2, "verify", "audit", err=ARGS_REQUIRED),
    orchestra(
        "verify_assertion_red_pass_result",
        "shared",
        1,
        "verify",
        "assertion-red",
        stdin='{"result": "pass"}',
        out=None,
    ),
    orchestra(
        "verify_assertion_red_invalid_json",
        "shared",
        2,
        "verify",
        "assertion-red",
        err="Expecting value",
    ),
    orchestra(
        "plugins_list_json_success", "bare", 0, "plugins", "list", "--format", "json", out="["
    ),
    orchestra("plugins_list_table_success", "bare", 0, "plugins", "list", out="scope\tid"),
    orchestra(
        "plugins_list_unknown_scope",
        "bare",
        2,
        "plugins",
        "list",
        "--scope",
        "nope",
        err="invalid choice",
    ),
    orchestra("plugins_missing_action", "bare", 2, "plugins", err=ARGS_REQUIRED),
    orchestra(
        "install_unknown_scope",
        "bare",
        2,
        "install",
        "--scope",
        "nope",
        err="invalid choice",
    ),
    orchestra("store_path_success", "shared", 0, "store", "path", out="{root}/.canon\n"),
    orchestra("store_path_json_success", "shared", 0, "store", "path", "--json", out=()),
    orchestra("store_path_no_store", "bare", 2, "store", "path", err=NO_STORE),
    orchestra("store_scan_success", "shared", 0, "store", "scan", out=None),
    orchestra("store_scan_no_store", "bare", 2, "store", "scan", err=NO_STORE),
    orchestra("store_recover_evidence_success", "shared", 0, "store", "recover-evidence", out=()),
    orchestra(
        "store_recover_evidence_no_store", "bare", 2, "store", "recover-evidence", err=NO_STORE
    ),
    orchestra(
        "store_run_list_success",
        "shared",
        0,
        "store",
        "run",
        "--",
        "list",
        "--type",
        "score:effort",
        out="{",
    ),
    orchestra(
        "store_run_unsupported",
        "shared",
        2,
        "store",
        "run",
        "--",
        "bogus",
        err="unsupported store operation 'bogus'",
    ),
    orchestra(
        "store_run_no_store",
        "bare",
        2,
        "store",
        "run",
        "--",
        "list",
        "--type",
        "score:effort",
        err=NO_STORE,
    ),
    orchestra("store_ensure_success", "bare", 0, "store", "ensure", "--json", out=()),
    orchestra("store_ensure_idempotent", "shared", 0, "store", "ensure", out="{root}/.canon\n"),
    orchestra(
        "project_add_no_store",
        "bare",
        2,
        "project",
        "add",
        err="Cannot open the store",
        env=(("HOME", "{root}/home"),),
    ),
    orchestra(
        "project_list_empty",
        "bare",
        0,
        "project",
        "list",
        "--json",
        out="[]\n",
        env=(("HOME", "{root}/home"),),
    ),
    orchestra(
        "project_remove_unknown",
        "bare",
        2,
        "project",
        "remove",
        "nope",
        err="No project is registered as nope",
        env=(("HOME", "{root}/home"),),
    ),
    orchestra("install_list_success", "bare", 0, "install", "--list", out="ID "),
    orchestra("sessions_aggregate_success", "bare", 0, "sessions", "aggregate", out=()),
    orchestra(
        "sessions_report_empty_root",
        "bare",
        0,
        "sessions",
        "report",
        "--records",
        "{root}/none",
        out=None,
    ),
    canon("validate_success", "shared", 0, "validate", out=("status", "errors", "records")),
    canon("validate_no_store", "bare", 1, "validate", out=("error", "message")),
    canon("list_success", "shared", 0, "list", "--type", "score:effort", out=("records", "count")),
    canon(
        "list_table_success",
        "shared",
        0,
        "list",
        "--type",
        "score:effort",
        "--format",
        "table",
        out="id ",
    ),
    canon("get_unsafe_id", "shared", 1, "get", "--id", "nope", out=("error", "message")),
    canon("get_missing_id", "shared", 2, "get", err=ARGS_REQUIRED),
    canon(
        "create_success",
        "fresh",
        0,
        "create",
        "--type",
        "score:effort",
        "--subject",
        "zed",
        "--payload",
        '{"goal": "g", "kind": "deliver"}',
        out=("ok", "op", "record", "store"),
    ),
    canon(
        "create_unknown_type",
        "shared",
        4,
        "create",
        "--type",
        "nope:x",
        "--subject",
        "s",
        "--payload",
        "{}",
        out=("error", "message"),
    ),
    canon(
        "create_bad_json",
        "shared",
        1,
        "create",
        "--type",
        "score:effort",
        "--subject",
        "s",
        "--payload",
        "{",
        out=("error", "message"),
    ),
    canon(
        "create_read_only",
        "shared",
        1,
        "--read-only",
        "create",
        "--type",
        "score:effort",
        "--subject",
        "s",
        "--payload",
        "{}",
        out=("error", "message"),
    ),
    canon(
        "update_unsafe_id",
        "shared",
        1,
        "update",
        "--id",
        "nope",
        "--transition",
        "x",
        out=("error", "message"),
    ),
    canon(
        "supersede_unsafe_id", "shared", 1, "supersede", "--id", "nope", out=("error", "message")
    ),
    canon("correct_unsafe_id", "shared", 1, "correct", "--id", "nope", out=("error", "message")),
    canon(
        "apply_unknown_op",
        "shared",
        1,
        "apply",
        stdin='{"op": "bogus"}\n',
        out=("ok", "op", "applied", "failed", "results", "store"),
    ),
    canon(
        "apply_empty",
        "shared",
        0,
        "apply",
        stdin="",
        out=("ok", "op", "applied", "failed", "results", "store"),
    ),
    canon("init_idempotent", "shared", 0, "init", out=("status", "store")),
    canon("init_not_a_repo", "bare", 1, "init", out=("error", "message")),
    canon("backup_success", "fresh", 0, "backup", out=("backup",)),
    canon("backup_no_store", "bare", 1, "backup", out=("error", "message")),
    canon("export_success", "fresh", 0, "export", "--out", "{root}/ops.jsonl", out=("ops",)),
    canon("export_missing_out", "shared", 2, "export", err=ARGS_REQUIRED),
    canon("schemas_show_success", "shared", 0, "schemas", "show", out=("schemas",)),
    canon(
        "schemas_sync_success",
        "fresh",
        0,
        "schemas",
        "sync",
        out=("status", "schemas", "errors", "migrated_records"),
    ),
    canon(
        "schemas_add_unknown_module",
        "shared",
        4,
        "schemas",
        "add",
        "nope",
        out=("error", "message"),
    ),
    canon("schemas_show_no_store", "bare", 0, "schemas", "show", out=("schemas",)),
    canon("merge_not_a_store", "shared", 1, "merge", "{root}/missing", out=("error", "message")),
    canon("import_missing_source", "shared", 2, "import", err=ARGS_REQUIRED),
]


def _commit_in(tree: str, name: str) -> tuple[tuple[str, ...], ...]:
    return (
        ("git", "-C", "{root}/.worktrees/" + tree, "add", "-A"),
        ("git", "-C", "{root}/.worktrees/" + tree, "commit", "-qm", name),
    )


CONFLICT = (
    *_commit_in("p1", "phase side"),
    *_commit_in("p1--a", "task side"),
)

COMMAND_WRITES_SUCCESS = [
    orchestra(
        "task_land_blueprint_success",
        "blueprint_wave",
        0,
        "task",
        "land",
        "a",
        "--evidence",
        "{root}/evidence.json",
        "--json",
        files=(("evidence.json", EVIDENCE),),
        out=(),
    ),
    orchestra(
        "wave_resolve_blueprint_success",
        "blueprint_wave",
        0,
        "wave",
        "resolve",
        "p1",
        "a",
        files=(
            (".worktrees/p1/x.txt", "phase\n"),
            (".worktrees/p1--a/x.txt", "task\n"),
            ("evidence.json", EVIDENCE),
        ),
        before=(
            *CONFLICT,
            ("task", "land", "a", "--evidence", "{root}/evidence.json", "--json"),
            ("exit", "1", "wave", "end", "p1"),
            ("write", "{root}/.worktrees/p1/x.txt", "merged\n"),
            ("git", "-C", "{root}/.worktrees/p1", "add", "x.txt"),
        ),
        out="resolved a: merge commit ",
    ),
    orchestra(
        "land_blueprint_success",
        "blueprint_landing",
        0,
        "land",
        "--phase",
        "p1",
        "--cwd",
        "{root}/.worktrees/p1",
        "--store",
        "{root}",
        files=(FAKE_GH_LAND,),
        env=FAKE_GH_ENV,
        out=("ok", "op", "draft", "pull_request", "checks", "statuses", "result"),
        err="reuse disabled: no allowed_signers at main\nsigning disabled: no signing key\n",
    ),
    orchestra(
        "wave_start_delivery_review_success",
        "fresh",
        0,
        "wave",
        "start",
        "p1",
        out="## a (",
    ),
    orchestra(
        "repair_end_success",
        "fresh",
        0,
        "repair",
        "end",
        "--phase",
        "p1",
        "--round",
        "1",
        "--base-revision",
        "HEAD",
        "--lane",
        "lane-1",
        "--fingerprint",
        "pytest::test_a",
        "--addressed",
        "pytest::test_a",
        "--summary",
        "Fixed lane-1",
        "--json",
        out=(
            "phase",
            "round",
            "base_revision",
            "result_revision",
            "lanes",
            "commits",
            "merged_lanes",
            "conflict_lane",
            "preserved_lanes",
            "outcome",
            "record_id",
        ),
    ),
    orchestra(
        "wave_resolve_success",
        "wave",
        0,
        "wave",
        "resolve",
        "p1",
        "a",
        files=(
            (".worktrees/p1/x.txt", "phase\n"),
            (".worktrees/p1--a/x.txt", "task\n"),
            ("evidence.json", EVIDENCE),
        ),
        before=(
            *CONFLICT,
            ("prove",),
            ("task", "land", "a", "--evidence", "{root}/evidence.json", "--json"),
            ("exit", "1", "wave", "end", "p1"),
            ("write", "{root}/.worktrees/p1/x.txt", "merged\n"),
            ("git", "-C", "{root}/.worktrees/p1", "add", "x.txt"),
        ),
        out="resolved a: merge commit ",
    ),
    orchestra(
        "wave_end_conflict_blocks",
        "wave",
        1,
        "wave",
        "end",
        "p1",
        files=(
            (".worktrees/p1/x.txt", "phase\n"),
            (".worktrees/p1--a/x.txt", "task\n"),
            ("evidence.json", EVIDENCE),
        ),
        before=(
            *CONFLICT,
            ("prove",),
            ("task", "land", "a", "--evidence", "{root}/evidence.json", "--json"),
        ),
        out="conflict merging a",
    ),
    orchestra(
        "land_success",
        "landing",
        0,
        "land",
        "--phase",
        "p1",
        "--cwd",
        "{root}/.worktrees/p1",
        "--store",
        "{root}",
        files=(FAKE_GH_LAND,),
        env=FAKE_GH_ENV,
        out=("ok", "op", "draft", "pull_request", "checks", "statuses", "result"),
        err="reuse disabled: no allowed_signers at main\nsigning disabled: no signing key\n",
    ),
    orchestra(
        "wave_start_conflict_blocks",
        "fresh",
        2,
        "wave",
        "start",
        "p1",
        before=(
            ("git", "-C", "{root}", "branch", "task/p1/a", "phase/p1"),
            (
                "git",
                "-C",
                "{root}",
                "worktree",
                "add",
                "-q",
                "{root}/.worktrees/p1--a",
                "task/p1/a",
            ),
            ("write", "{root}/.worktrees/p1/x.txt", "phase\n"),
            ("write", "{root}/.worktrees/p1--a/x.txt", "task\n"),
            *CONFLICT,
        ),
        err="conflicts",
    ),
    orchestra(
        "merge_evidence_success",
        "landing",
        0,
        "merge-evidence",
        "--phase",
        "p1",
        "--cwd",
        "{root}/.worktrees/p1",
        "--store",
        "{root}",
        files=(FAKE_GH_LAND,),
        env=FAKE_GH_ENV,
        before=(("land", "--phase", "p1", "--cwd", "{root}/.worktrees/p1", "--store", "{root}"),),
        out=(
            "phase",
            "provider",
            "pull_request",
            "head",
            "phase_verification",
            "proof_packet",
            "required_checks",
            "checks",
            "recommendation",
            "blockers",
            "observation",
        ),
    ),
    orchestra(
        "verify_verdict_missing_claim_records",
        "fresh",
        1,
        "verify",
        "verdict",
        "--at",
        "HEAD",
        "--base",
        "HEAD",
        "X",
        files=(
            BASE_CONFIG,
            (".tuner/manifest.json", '{"claims": []}'),
            (".tuner/allowed_signers", ""),
        ),
        before=(
            ("git", "-C", "{root}", "add", "orchestra.toml", ".tuner"),
            ("git", "-C", "{root}", "commit", "-qm", "manifest"),
        ),
        out='{"result":"fail"',
    ),
    orchestra(
        "levels_run_success",
        "fresh",
        0,
        "levels",
        "run",
        "--trigger",
        "phase-verify",
        "--base",
        "main",
        *LEVELS_REVISION,
        files=(LEVELS_CONFIG,),
        out=("ok", "trigger", "results", "levels", "warnings"),
    ),
    orchestra(
        "levels_start_success",
        "fresh",
        0,
        "levels",
        "start",
        "--trigger",
        "phase-verify",
        "--base",
        "main",
        *LEVELS_REVISION,
        files=(LEVELS_CONFIG,),
        out=("ok", "op", "run_id", "trigger", "warnings"),
    ),
    orchestra(
        "levels_poll_success",
        "fresh",
        0,
        "levels",
        "poll",
        "--run-id",
        "finished",
        files=(LEVELS_REQUEST, LEVELS_RESULT),
        out=("run_id", "state", "reason", "duration_s", "results", "levels"),
    ),
    orchestra(
        "levels_cancel_success",
        "fresh",
        0,
        "levels",
        "cancel",
        "--run-id",
        "finished",
        files=(LEVELS_REQUEST, LEVELS_RESULT),
        out=("ok", "op", "run_id", "state"),
    ),
    orchestra(
        "levels_collect_success",
        "fresh",
        0,
        "levels",
        "collect",
        "--run-id",
        "finished",
        "--phase",
        "p1",
        "--effort",
        "alpha",
        files=(LEVELS_CONFIG, LEVELS_REQUEST, LEVELS_RESULT),
        out=("ok", "op", "run_id", "results", "levels", "awaiting_input", "records"),
    ),
    orchestra(
        "levels_collect_failed",
        "fresh",
        1,
        "levels",
        "collect",
        "--run-id",
        "finished",
        "--phase",
        "p1",
        "--effort",
        "alpha",
        files=(LEVELS_CONFIG, LEVELS_REQUEST, LEVELS_FAILED_RESULT),
        out=("ok", "op", "run_id", "results", "levels", "awaiting_input", "records"),
    ),
    orchestra(
        "levels_collect_awaiting",
        "fresh",
        4,
        "levels",
        "collect",
        "--run-id",
        "finished",
        "--phase",
        "p1",
        "--effort",
        "alpha",
        files=(LEVELS_BLOCKING_REVIEW_CONFIG, LEVELS_REQUEST, LEVELS_AWAITING_RESULT),
        out=("ok", "op", "run_id", "results", "levels", "awaiting_input", "records"),
    ),
    orchestra(
        "levels_record_success",
        "fresh",
        0,
        "levels",
        "record",
        "--check",
        "review",
        "--input",
        "review-output.txt",
        "--trigger",
        "phase-verify",
        "--phase",
        "p1",
        "--effort",
        "alpha",
        *LEVELS_REVISION,
        files=(LEVELS_CONFIG, LEVELS_REVIEW_INPUT),
        out=("ok", "op", "record"),
    ),
    orchestra(
        "levels_stats_success",
        "fresh",
        0,
        "levels",
        "stats",
        files=(LEVELS_CONFIG,),
        out=("ok", "checks"),
    ),
    orchestra(
        "levels_tune_success",
        "fresh",
        0,
        "levels",
        "tune",
        out=("ok", "proposals"),
    ),
    orchestra(
        "levels_init_existing_catalog",
        "fresh",
        0,
        "levels",
        "init",
        files=(LEVELS_CONFIG,),
        out="",
        err="already declares [checks] or [levels]; nothing to write",
    ),
    orchestra(
        "levels_baseline_unknown_check",
        "fresh",
        2,
        "levels",
        "baseline",
        "nope",
        files=(LEVELS_CONFIG,),
        out="",
        err="unknown check: nope",
    ),
    orchestra(
        "levels_quarantine_success",
        "fresh",
        0,
        "levels",
        "quarantine",
        "--check",
        "ok",
        "--reason",
        "upstream outage",
        "--expires",
        "2999-01-01",
        "--approver",
        "ada",
        "--key",
        "{root}/keys/quarantine_key",
        files=(LEVELS_CONFIG,),
        out=("ok", "op", "record"),
    ),
    orchestra(
        "levels_quarantine_without_terminal",
        "fresh",
        2,
        "levels",
        "quarantine",
        "--check",
        "ok",
        "--reason",
        "upstream outage",
        "--expires",
        "2999-01-01",
        "--approver",
        "ada",
        "--key",
        "{root}/keys/quarantine_key",
        files=(LEVELS_CONFIG,),
        stdin="ok\n",
        out="",
        err="interactive terminal",
    ),
    orchestra(
        "levels_quarantine_unknown_check",
        "fresh",
        2,
        "levels",
        "quarantine",
        "--check",
        "nope",
        "--reason",
        "upstream outage",
        "--expires",
        "2999-01-01",
        "--approver",
        "ada",
        "--key",
        "{root}/keys/quarantine_key",
        files=(LEVELS_CONFIG,),
        out="",
        err="unknown check: nope",
    ),
    orchestra(
        "levels_parity_problems",
        "shared",
        1,
        "levels",
        "parity",
        out=("ok", "problems", "warnings"),
    ),
    orchestra(
        "effort_autonomy_change_success",
        "fresh",
        0,
        "effort",
        "autonomy",
        "alpha",
        "auto-plan",
        out="alpha: autonomy auto-plan",
    ),
    orchestra(
        "place_success",
        "fresh",
        0,
        "place",
        "alpha",
        "zone",
        before=(
            (
                "canon",
                "create",
                "--type",
                "composer:area",
                "--subject",
                "zone",
                "--payload",
                '{"title": "Zone"}',
                "--body",
                "## Scope\n\nAll.",
            ),
        ),
        out="alpha\n",
    ),
    orchestra(
        "close_phase_success",
        "fresh",
        0,
        "close",
        "--phase",
        "p1",
        files=(FAKE_GH,),
        env=FAKE_GH_ENV,
        before=(LANDING,),
        out=(
            "ok",
            "op",
            "phase",
            "pull_request",
            "ready",
            "refusals",
            "actions",
            "message",
            "milestone",
            "provides",
            "repairs",
        ),
    ),
    orchestra(
        "close_all_landed_success",
        "fresh",
        0,
        "close",
        "--all",
        files=(FAKE_GH,),
        env=FAKE_GH_ENV,
        before=(LANDING,),
        out=("ok", "op", "phases", "errors"),
    ),
    orchestra(
        "hook_start_closes_landed_phase",
        "fresh",
        0,
        "hook-start",
        files=(FAKE_GH,),
        env=FAKE_GH_ENV,
        before=(LANDING,),
        stdin="{}",
        out=(),
    ),
    orchestra(
        "verify_audit_records_observation",
        "fresh",
        0,
        "verify",
        "audit",
        "--base",
        "HEAD",
        "--head",
        "HEAD",
        files=(BASE_CONFIG, (".tuner/manifest.json", '{"claims": []}')),
        before=(
            ("git", "-C", "{root}", "add", "orchestra.toml", ".tuner"),
            ("git", "-C", "{root}", "commit", "-qm", "manifest"),
        ),
        out=(),
    ),
    orchestra(
        "verify_bind_success",
        "fresh",
        0,
        *BIND,
        before=(OBSERVATION,),
        out=(),
    ),
    orchestra(
        "verify_ingest_success",
        "fresh",
        0,
        "verify",
        "ingest",
        "--bundle",
        "{root}/signed-bundle.json",
        out=("findings", "written"),
    ),
    orchestra(
        "verify_unbind_success",
        "fresh",
        0,
        "verify",
        "unbind",
        "--id",
        "{id:tuner:evidence-binding:bind:{id:tuner:evidence-observation:obs}:C}",
        before=(OBSERVATION, BIND),
        out=(),
    ),
]

FAKE_CLAUDE_BUILDS = fake_claude("(tree / 'BROKEN').write_text('x')")
FAKE_CLAUDE_BLOCKS = fake_claude("reply = 'BLOCKED a: R1 cannot hold'")
DELIVER_LATEST = (
    ".git/orchestra/deliver/p1/latest.json",
    json.dumps({"run_id": "finished"}),
)
DELIVER_READY_RESULT = (
    ".git/orchestra/deliver/p1/runs/finished/result.json",
    json.dumps(
        {
            "run_id": "finished",
            "phase": "p1",
            "reason": "completed",
            "ok": True,
            "exit_code": 0,
            "result": "ready",
            "url": "https://github.com/o/r/pull/7",
            "blocker": "",
            "duration_s": 0.1,
        }
    ),
)
DELIVER_DRAFT_RESULT = (
    ".git/orchestra/deliver/p1/runs/finished/result.json",
    json.dumps(
        {
            "run_id": "finished",
            "phase": "p1",
            "reason": "completed",
            "ok": False,
            "exit_code": 1,
            "result": "draft",
            "url": "https://github.com/o/r/pull/7",
            "blocker": "task a blocked",
            "duration_s": 0.1,
        }
    ),
)

DELIVER_RUN = [
    orchestra(
        "deliver_run_ready",
        "deliver",
        0,
        "deliver",
        "run",
        "ph",
        files=(FAKE_CLAUDE_BUILDS, FAKE_GH_LAND),
        env=FAKE_GH_ENV,
        out=("ok", "op", "phase", "result", "url", "blocker"),
        err="repair round 1: repaired",
    ),
    orchestra(
        "deliver_run_draft",
        "deliver",
        1,
        "deliver",
        "run",
        "ph",
        files=(FAKE_CLAUDE_BLOCKS, FAKE_GH_LAND),
        env=FAKE_GH_ENV,
        out=("ok", "op", "phase", "result", "url", "blocker"),
        err="landing a Draft pull request",
    ),
    orchestra(
        "deliver_run_without_blueprint",
        "shared",
        2,
        "deliver",
        "run",
        "p1",
        err="no active score:blueprint",
    ),
    orchestra("deliver_run_no_store", "bare", 2, "deliver", "run", "p1", err=NO_STORE),
    orchestra(
        "deliver_start_ready",
        "deliver",
        0,
        "deliver",
        "start",
        "ph",
        files=(FAKE_CLAUDE_BUILDS, FAKE_GH_LAND),
        env=FAKE_GH_ENV,
        before=(("deliver", "run", "ph"),),
        out=("ok", "op", "phase", "run_id", "pid", "log", "worker_log"),
    ),
    orchestra(
        "deliver_start_without_blueprint",
        "shared",
        2,
        "deliver",
        "start",
        "p1",
        err="no active score:blueprint",
    ),
    orchestra("deliver_start_no_store", "bare", 2, "deliver", "start", "p1", err=NO_STORE),
    orchestra(
        "deliver_merge_cancel_requires_head",
        "shared",
        2,
        "deliver",
        "merge",
        "p1",
        "--cancel",
        err="the following arguments are required: --head",
    ),
    orchestra(
        "deliver_poll_ready",
        "fresh",
        0,
        "deliver",
        "poll",
        "p1",
        files=(DELIVER_LATEST, DELIVER_READY_RESULT),
        out=(
            "ok",
            "op",
            "phase",
            "run_id",
            "state",
            "reason",
            "exit_code",
            "result",
            "url",
            "blocker",
            "duration_s",
            "recent_events",
        ),
    ),
    orchestra(
        "deliver_poll_draft",
        "fresh",
        1,
        "deliver",
        "poll",
        "p1",
        files=(DELIVER_LATEST, DELIVER_DRAFT_RESULT),
        out=(
            "ok",
            "op",
            "phase",
            "run_id",
            "state",
            "reason",
            "exit_code",
            "result",
            "url",
            "blocker",
            "duration_s",
            "recent_events",
        ),
    ),
    orchestra(
        "deliver_poll_missing",
        "fresh",
        2,
        "deliver",
        "poll",
        "p1",
        err="no detached deliver run",
    ),
    orchestra(
        "deliver_cancel_completed",
        "fresh",
        0,
        "deliver",
        "cancel",
        "p1",
        files=(DELIVER_LATEST, DELIVER_READY_RESULT),
        out=("ok", "op", "phase", "run_id", "state"),
    ),
    orchestra(
        "deliver_cancel_missing",
        "fresh",
        2,
        "deliver",
        "cancel",
        "p1",
        err="no detached deliver run",
    ),
]

QUEUE = [
    orchestra("queue_add", "queue", 0, "deliver", "queue", "add", "launch", out=("item",)),
    orchestra("queue_remove", "queue", 0, "deliver", "queue", "remove", "launch", out=("removed",)),
    orchestra("queue_list", "queue", 0, "deliver", "queue", "list", out=("items",)),
    orchestra(
        "queue_start",
        "queue",
        0,
        "deliver",
        "queue",
        "start",
        "--until",
        "2099-01-01T00:00:00+00:00",
        out=("state", "run_id", "pid"),
    ),
    orchestra("queue_poll", "queue", 0, "deliver", "queue", "poll", out=()),
    orchestra("queue_cancel", "queue", 2, "deliver", "queue", "cancel", out=()),
    orchestra(
        "queue_add_invalid", "queue", 2, "deliver", "queue", "add", "unknown", err="does not exist"
    ),
    orchestra(
        "queue_remove_invalid", "queue", 2, "deliver", "queue", "remove", err="provide a slug"
    ),
    orchestra("queue_list_invalid", "bare", 2, "deliver", "queue", "list", err="git"),
    orchestra(
        "queue_start_invalid",
        "queue",
        2,
        "deliver",
        "queue",
        "start",
        "--until",
        "2000-01-01T00:00:00+00:00",
        err="must be in the future",
    ),
    orchestra("queue_poll_stopped", "queue", 1, "deliver", "queue", "poll", out=()),
    orchestra("queue_poll_invalid", "queue", 2, "deliver", "queue", "poll", err="no detached"),
    orchestra("queue_poll_running", "queue", 3, "deliver", "queue", "poll", out=()),
]


GROUPS: dict[str, list[Case]] = {
    "conductor_suite_gate": CONDUCTOR_SUITE_GATE,
    "conductor_wave_task": CONDUCTOR_WAVE_TASK,
    "conductor_land_close": CONDUCTOR_LAND_CLOSE,
    "conductor_workflow": CONDUCTOR_WORKFLOW,
    "views": VIEWS,
    "light_components": LIGHT_COMPONENTS,
    "tuner_canon_stage": TUNER_CANON_STAGE,
    "command_writes": COMMAND_WRITES_SUCCESS,
    "deliver_run": DELIVER_RUN,
    "queue": QUEUE,
}


@pytest.fixture
def worlds(
    shared_world: Path,
    fresh_world: Path,
    wave_world: Path,
    landing_world: Path,
    blueprint_wave_world: Path,
    blueprint_landing_world: Path,
    deliver_world: Path,
    bare_dir: Path,
    queue_world: Path,
) -> dict[str, Path]:
    return {
        "deliver": deliver_world,
        "shared": shared_world,
        "fresh": fresh_world,
        "wave": wave_world,
        "landing": landing_world,
        "blueprint_wave": blueprint_wave_world,
        "blueprint_landing": blueprint_landing_world,
        "bare": bare_dir,
        "queue": queue_world,
    }


@pytest.fixture
def queue_world(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    if request.node.callspec.params["case"].world != "queue":
        return tmp_path_factory.getbasetemp()
    from tests.deliver.test_milestone_loop import world

    _, repo, _ = world(tmp_path_factory.mktemp("queue"))
    return repo


PLACEHOLDER = re.compile(r"\{(id|revision):([^:{}]+:[^:{}]+):([^{}]+)\}|\{token\}")


def _fill(match: re.Match[str], root: Path) -> str:
    project = open_store(root)
    if match.group(1) is None:
        return project.change_token()
    record = project.resolve(match.group(2), match.group(3))
    return record["id"] if match.group(1) == "id" else record["revision"]


def format_text(text: str, root: Path) -> str:
    text = text.replace("{root}", str(root))
    while (filled := PLACEHOLDER.sub(lambda match: _fill(match, root), text)) != text:
        text = filled
    return text


def _params() -> list[object]:
    return [
        pytest.param(case, id=f"{group}-{case.name}")
        for group, cases in GROUPS.items()
        for case in cases
    ]


def prepare(case: Case, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if case.name in {"queue_remove", "queue_start"}:
        from orchestra.canon.workspace import Workspace

        queue_store.add(Workspace(root), root, "launch")
    if case.name == "queue_start":

        def launch(repo: Path, run_dir: Path, driver_fd: int) -> job.StartedDeliver:
            return job.StartedDeliver(
                run_dir.name, 100, run_dir / "worker.log", run_dir / "worker.log"
            )

        monkeypatch.setattr(queue_job, "_launch", launch)
        monkeypatch.setattr(pinned_code, "export", lambda repo, destination: destination)
    if case.name in {"queue_poll", "queue_poll_stopped", "queue_cancel", "queue_poll_running"}:
        queue_dir = queue_store.directory(root)
        run_dir = job.runs_dir(queue_dir) / "test"
        run_dir.mkdir(parents=True)
        job.write_json(queue_dir / "latest.json", {"run_id": "test"})
        if case.name in {"queue_poll", "queue_poll_stopped"}:
            complete = case.name == "queue_poll"
            job.write_json(
                run_dir / "result.json",
                {
                    "reason": "complete" if complete else "no-quota",
                    "exit_code": 0 if complete else 1,
                },
            )
        if case.name == "queue_poll_running":
            monkeypatch.setattr(job, "lock_held", lambda path: True)
    for relative, text in case.files:
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        if relative.startswith("bin/"):
            target.chmod(0o755)
    if case.name in ("levels_quarantine_success", "levels_quarantine_without_terminal"):
        monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)
        trust(root, temporary_key(root / "keys"))
    if case.name == "levels_quarantine_success":
        monkeypatch.setattr(quarantine, "confirm_on_terminal", lambda check_id: None)
    if case.name == "levels_tune_success":
        seed_tune_runs(root)
    if case.name == "verify_ingest_success":
        seed_signed_bundle(root, root / "signed-bundle.json")
    for name, value in case.env:
        monkeypatch.setenv(name, format_text(value, root).replace("{path}", os.environ["PATH"]))
    for step in case.before:
        if step[0] == "prove":
            prove_requirement(root)
            continue
        if step[0] == "write":
            Path(format_text(step[1], root)).write_text(step[2], encoding="utf-8")
            continue
        if step[0] == "git":
            subprocess.run(
                ["git", *(format_text(part, root) for part in step[1:])],
                check=True,
                capture_output=True,
            )
            continue
        expected = 0
        if step[0] == "exit":
            expected, step = int(step[1]), step[2:]
        retry = step[0] == "retry"
        tool, argv = ("canon", step[1:]) if step[0] == "canon" else (case.tool, step[retry:])
        argv = [format_text(part, root) for part in argv]
        done = invoke(tool, argv, root)
        for _ in range(99 if retry else 0):
            if done.code == expected:
                break
            time.sleep(0.1)
            done = invoke(tool, argv, root)
        assert done.code == expected, (case.name, step, done.out, done.err)


@pytest.mark.parametrize("case", _params())
def test_verb_exit_code_and_shape(
    case: Case, worlds: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = worlds[case.world]
    prepare(case, root, monkeypatch)
    result = invoke(
        case.tool,
        [format_text(part, root) for part in case.argv],
        root,
        format_text(case.stdin, root),
    )
    assert result.code == case.code, (result.out, result.err)
    if case.out is None:
        assert result.out == ""
    elif isinstance(case.out, tuple):
        if case.out:
            assert sorted(json.loads(result.out)) == sorted(case.out)
        else:
            assert isinstance(json.loads(result.out), dict)
    else:
        assert result.out.startswith(format_text(case.out, root)), result.out
    if case.err:
        assert case.err in result.err, result.err
    else:
        assert result.err == ""

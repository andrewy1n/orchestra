"""Check that each `orchestra` command declares the record types it writes."""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Callable, Iterator, Mapping
from functools import partial
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort, use_legacy_planning_schema
from conductor_support import make_landed
from deliver_run_support import PHASE_CHECKS, REVIEW_PASS, Call, FakeRunner, needs_work, start_run
from deliver_support import BLUEPRINT_BODY, EFFORT, PHASE, add_blueprint, git, make_world
from quarantine_support import temporary_key

from orchestra.canon.backend import open_backend
from orchestra.canon.project import open_store
from orchestra.cli import build_parser
from orchestra.conductor.briefs.command_writes import (
    COMMAND_WRITES,
    READ_ONLY,
    WRITES_ANY_RECORD_TYPE,
    WRITES_ONLY_ON_APPLY_AGAINST_LEGACY_EVIDENCE,
)
from orchestra.conductor.landing.repair_round import end_repair_round
from orchestra.conductor.verification.repair_records import open_repair
from orchestra.score.planning.artifact_records import publish
from orchestra.score.planning.artifacts import compute_blueprint_contract_sha256
from orchestra.score.planning.templates import blueprint_scaffold
from orchestra.stage import deliver, plan_write
from orchestra.stage.deliver import milestone
from orchestra.tools import Git
from orchestra.tuner.evidence.bundle import sign_bundle, write_bundle
from orchestra.tuner.evidence.levels import build_check_run_payload
from tests.deliver.test_deliver_respond import _PUBLISH_CONFIG, _publish_jobs, _row, _world
from tests.deliver.test_merge_loop_ci import CONFIG, Pull, behave, evidence, evidence_source
from tests.deliver.test_milestone_loop import (
    SLUG as MILESTONE_SLUG,
)
from tests.deliver.test_milestone_loop import (
    MilestonePulls,
    install_evidence,
)
from tests.deliver.test_milestone_loop import (
    runner as milestone_runner,
)
from tests.deliver.test_milestone_loop import (
    world as milestone_world,
)
from tests.interfaces.interfaces_support import (
    build_blueprint_wave_world,
    build_deliver_world,
    build_landing_world,
    build_world,
    invoke,
)
from tests.interfaces.test_cli_exit_codes import GROUPS, Case, format_text, orchestra, prepare
from tests.stage.test_plan_write import PASS, phase_record, reply, scripted, world

Snapshot = dict[str, tuple[str, str]]


def _cases() -> list[Case]:
    return [case for cases in GROUPS.values() for case in cases if case.tool == "orchestra"]


def _snapshot(root: Path) -> Snapshot:
    if not (root / ".git").exists():
        return {}
    return {
        record["id"]: (record["record_type"], record["revision"])
        for record in open_store(root).records()
    }


def _written_types(before: Snapshot, after: Snapshot) -> set[str]:
    return {
        kind
        for record_id, (kind, revision) in after.items()
        if before.get(record_id) != (kind, revision)
    }


def _command_path(argv: tuple[str, ...]) -> str:
    args, _ = build_parser().parse_known_args(list(argv))
    return " ".join(args.command_path)


def _run(case: Case, root: Path, monkeypatch: pytest.MonkeyPatch) -> set[str]:
    prepare(case, root, monkeypatch)
    before = _snapshot(root)
    invoke(
        case.tool,
        [format_text(part, root) for part in case.argv],
        root,
        format_text(case.stdin, root),
    )
    return _written_types(before, _snapshot(root))


class Worlds:
    def __init__(self, factory: pytest.TempPathFactory) -> None:
        self._factory = factory
        self._shared: Path | None = None

    def root(self, world: str) -> Path:
        if world == "bare":
            return self._factory.mktemp("bare")
        if world == "shared":
            if self._shared is None:
                self._shared = build_world(self._factory.mktemp("shared"))
            return self._shared
        if world == "landing":
            return build_landing_world(self._factory.mktemp(world))
        if world == "blueprint_wave":
            return build_blueprint_wave_world(self._factory.mktemp(world))
        if world == "blueprint_landing":
            return build_landing_world(self._factory.mktemp(world), blueprint=True)
        if world == "queue":
            _, repo, _ = milestone_world(self._factory.mktemp(world))
            return repo
        if world == "deliver":
            return build_deliver_world(self._factory.mktemp(world))
        return build_world(self._factory.mktemp(world), wave_started=world == "wave")


def _observe(cases: list[Case], factory: pytest.TempPathFactory) -> dict[str, set[str]]:
    worlds = Worlds(factory)
    observed: dict[str, set[str]] = {}
    for case in cases:
        with pytest.MonkeyPatch.context() as patch:
            written = _run(case, worlds.root(case.world), patch)
        if written:
            observed.setdefault(_command_path(case.argv), set()).update(written)
    return observed


def _problems(
    declared: Mapping[str, tuple[str, ...]], observed: Mapping[str, set[str]]
) -> list[str]:
    problems = [
        f"{path}: writes {kind} but does not declare it"
        for path, kinds in sorted(observed.items())
        for kind in sorted(kinds - set(declared.get(path, ())))
    ]
    problems += [
        f"{path}: declares {kind} but no case writes it"
        for path, kinds in sorted(declared.items())
        for kind in sorted(set(kinds) - observed.get(path, set()))
    ]
    return problems


def _review_follow_ups(default: Callable[[Call], str | None]) -> FakeRunner:
    initial = needs_work()
    late_bug = initial.replace("R1", "R2")
    late_test = (
        initial.replace("R1", "R3")
        .replace("behavior-bug", "missing-test")
        .replace("    locations:", "    escape: The tests omit this input.\n    locations:")
    )
    extra = late_test[late_test.index("  - task:") : late_test.index("integration:")]
    late = late_bug.replace("integration:", extra + "integration:", 1)
    reviews = iter((initial, late))

    def jobs(call: Call) -> str | None:
        if call.role == "review":
            return next(reviews, REVIEW_PASS)
        if call.role == "repair":
            path = call.cwd / "repair.txt"
            with path.open("a", encoding="utf-8") as writer:
                writer.write("repaired\n")
            return None
        return default(call)

    return FakeRunner(jobs)


def _observe_repair_commands(root: Path) -> dict[str, set[str]]:
    project, repo = make_world(root)
    git_client = Git(repo)
    phase = project.find("score:phase", PHASE)
    assert phase is not None
    git_client.add_detached_worktree(repo / ".worktrees" / PHASE, git_client.head())
    commands = [
        (
            "open",
            "Broken",
            "--effort",
            EFFORT,
            "--observed",
            "Zero",
            "--expected",
            "One",
            "--regression-test",
            "tests/test_broken.py::test_broken",
        ),
        ("reproduce", "broken", "--command", "false"),
        ("approve-exception", "broken", "--reason", "Timing"),
        ("sign-off", "broken", "--phase", PHASE),
        ("prove", "--phase", PHASE),
        ("resolve", "broken", "--resolution", "wont-fix", "--reason", "Obsolete"),
    ]
    observed: dict[str, set[str]] = {}
    for verb, *args in commands:
        if verb == "sign-off":
            project.update(phase["id"], payload={"repairs": ["broken"]})
            project.create(
                record_type="conductor:landing",
                subject=PHASE,
                payload={
                    "phase": PHASE,
                    "effort": EFFORT,
                    "number": 1,
                    "url": "https://github.com/o/r/pull/1",
                    "head_sha": git_client.head(),
                    "result": "success",
                },
            )
        if verb == "resolve":
            project.update(phase["id"], transition="in_progress")
        before = _snapshot(repo)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("orchestra.conductor.cli.repair_records._confirm", lambda *_: None)
            result = invoke("orchestra", ["repair", verb, *args], repo)
        assert result.code in ((1,) if verb == "reproduce" else (0, 1) if verb == "prove" else (0,))
        observed[f"repair {verb}"] = _written_types(before, _snapshot(repo))
    return observed


def _observe_idea_commands(root: Path) -> dict[str, set[str]]:
    project, repo = make_world(root, blueprint=False)
    revision = publish(project, "research", repo / "research.md", b"# Findings\n")["id"]
    commands = [
        ("open", "Why", "--problem", "P", "--success", "S", "--question", "Q"),
        ("research", "why", "--revision", revision),
        ("answer", "why", "--text", "Because."),
        ("open", "Go", "--problem", "P", "--success", "S"),
        ("promote", "go", "--phase", PHASE),
        ("open", "Drop"),
        ("dismiss", "drop", "--reason", "wont-do"),
    ]
    observed: dict[str, set[str]] = {}
    for verb, *args in commands:
        before = _snapshot(repo)
        result = invoke("orchestra", ["idea", verb, *args], repo)
        assert result.code == 0, result.err
        observed.setdefault(f"idea {verb}", set()).update(_written_types(before, _snapshot(repo)))
    return observed


def _observe_close_with_repair(root: Path) -> set[str]:
    landed = make_landed(root, shared_repo=True)
    open_repair(
        landed.project,
        "slow-walk",
        title="Slow walk",
        source="manual",
        observed="Slow",
        expected="Fast",
        fields={
            "effort": "alpha",
            "proof": "visual",
            "exception": "No repro",
            "exception_approved_by": "Pat",
        },
    )
    phase = landed.project.resolve("score:phase", "p1")
    landed.project.update(phase["id"], payload={"repairs": ["slow-walk"]})
    merge = git(landed.repo, "rev-parse", "main")
    gh = landed.repo / "bin" / "gh"
    gh.parent.mkdir()
    reply = json.dumps(
        {"state": "MERGED", "headRefOid": landed.head, "mergeCommit": {"oid": merge}}
    )
    gh.write_text(
        '#!/bin/sh\nif [ "$1" = "--version" ]; then echo "gh version 2.60.0"; exit 0; fi\n'
        f"echo '{reply}'\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    before = _snapshot(landed.repo)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("PATH", f"{gh.parent}{os.pathsep}{os.environ['PATH']}")
        result = invoke("orchestra", ["close", "--phase", "p1"], landed.repo)
    assert result.code == 0, result.err
    return _written_types(before, _snapshot(landed.repo))


def _observe_merge(root: Path) -> set[str]:
    config = (
        CONFIG
        + """
[levels.merged]
trigger = "post-merge"
area = "general"
budget = 60
checks = ["clean"]
"""
    )
    project, repo = make_world(root, blueprint=False, config=config)
    git(repo, "remote", "add", "origin", ".")
    updates = [
        ("composer:component", "catalog", {"area": "general"}, "## Responsibility\n\nCatalog"),
        ("composer:interface", "catalog-api", {"connects": ["catalog"]}, "## Provides\n\nReads"),
        (
            "composer:architecture-decision",
            "local-catalog",
            {"status": "accepted", "affects": ["catalog"]},
            "## Rationale\n\nLocal reads",
        ),
        (
            "score:standing-constraint",
            "adapter-boundary",
            {"area": "general", "rule": "Use adapters", "check": "clean"},
            "## Basis\n\nStore access",
        ),
    ]
    architecture = [
        {"op": "create", "type": kind, "subject": name, "payload": payload, "body": body}
        for kind, name, payload, body in updates
    ]
    add_blueprint(project, BLUEPRINT_BODY.removesuffix("none\n") + json.dumps(architecture))
    key = temporary_key(root / "keys")
    kind, blob = key.with_suffix(".pub").read_text().split()[:2]
    signers = repo / ".tuner" / "allowed_signers"
    signers.parent.mkdir(exist_ok=True)
    signers.write_text(f'ci namespaces="tuner-check" {kind} {blob}\n')
    git(repo, "add", "-f", str(signers))
    git(repo, "commit", "-qm", "Configure CI signer")
    pull = Pull(repo)
    pull.conclusion = "failure"
    argv = ["deliver", "run", PHASE]

    def download(detected_repo: Path, sha: str, directory: Path) -> list[Path]:
        assert detected_repo == repo
        payload = build_check_run_payload(
            subject="merged",
            check="clean",
            kind="static",
            trigger="post-merge",
            levels=("merged",),
            revision=sha,
            result="fail",
            effort="",
            phase="merged",
        )
        bundle = directory / "post-merge.json"
        write_bundle(bundle, sign_bundle([payload], key))
        return [bundle]

    runner = _review_follow_ups(behave)
    before = _snapshot(repo)
    with pytest.MonkeyPatch.context() as patch:
        evidence_source(patch, pull, lambda head: evidence(head, "pass"))
        patch.setattr(
            deliver,
            "deliver",
            partial(
                deliver.deliver,
                adapter_for=lambda spec: runner,
                client_for=lambda tree: pull,
            ),
        )
        patch.setattr("orchestra.stage.ingest._fetch", download)
        ready = invoke("orchestra", argv, repo)
        assert ready.code == 0, ready.err
        git(repo, "merge", "--squash", "phase/" + PHASE)
        git(repo, "commit", "-qm", "Squash phase")
        pull.merged = True
        closed = invoke("orchestra", argv, repo)
        assert closed.code == 0, closed.err
    return _written_types(before, _snapshot(repo))


def test_every_declared_command_matches_its_writes(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    observed = _observe(_cases(), tmp_path_factory)
    observed.update(_observe_repair_commands(tmp_path_factory.mktemp("repair-records")))
    for path, written in _observe_idea_commands(tmp_path_factory.mktemp("idea-commands")).items():
        observed.setdefault(path, set()).update(written)
    observed.setdefault("close", set()).update(
        _observe_close_with_repair(tmp_path_factory.mktemp("close-repair"))
    )
    observed["deliver run"].update(_observe_merge(tmp_path_factory.mktemp("deliver-merge")))
    project, repo = world(tmp_path_factory.mktemp("plan-write"))
    outline = (
        phase_record(project).get("body", "").replace("\n\np\n", "\n\nA new problem statement.\n")
    )
    runner = scripted([reply(outline=outline), PASS])
    before = _snapshot(repo)
    argv = ("plan", "write", PHASE)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(plan_write, "configured_adapter", lambda spec: runner)
        result = invoke("orchestra", list(argv), repo)
    assert result.code == 0, result.err
    observed[_command_path(argv)] = _written_types(before, _snapshot(repo))
    root = tmp_path_factory.mktemp("artifact")
    seed_effort(make_project(root))
    source = root / "design.md"
    source.write_text("# Design", encoding="utf-8")
    before = _snapshot(root)
    argv = ("artifact", "publish", "design", str(source))
    result = invoke("orchestra", list(argv), root)
    assert result.code == 0, result.err
    published = _snapshot(root)
    observed[_command_path(argv)] = _written_types(before, published)
    (revision_id,) = published.keys() - before.keys()
    argv = ("artifact", "associate", revision_id, "--effort", "alpha")
    result = invoke("orchestra", list(argv), root)
    assert result.code == 0, result.err
    observed[_command_path(argv)] = _written_types(published, _snapshot(root))

    runner = _review_follow_ups(_publish_jobs)
    run, client = _world(tmp_path_factory.mktemp("respond"), runner, _PUBLISH_CONFIG)
    client.rows = (_row(1, "/fix a defect"),)
    root = run.ready.place.repo
    before = _snapshot(root)
    argv = ("deliver", "respond", run.phase)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            deliver,
            "respond_to_reviews",
            partial(
                deliver.respond_to_reviews,
                adapter_for=lambda spec: runner,
                client_for=lambda tree: client,
            ),
        )
        result = invoke("orchestra", list(argv), root)
    assert result.code == 0, result.err
    observed[_command_path(argv)] = _written_types(before, _snapshot(root))

    project, repo = make_world(tmp_path_factory.mktemp("resolve"), config=PHASE_CHECKS)
    run = start_run(project, repo, FakeRunner())
    tree = run.ready.place.worktree
    end_repair_round(
        project,
        repo,
        PHASE,
        round_number=1,
        base_revision=git(tree, "rev-parse", "HEAD"),
        lanes=["lane-1"],
        failure_fingerprints=["check:clean"],
        outcome="contract-contradiction",
        summary="The change would violate the contract.",
    )
    before = _snapshot(repo)
    argv = ("deliver", "resolve", PHASE)
    result = invoke("orchestra", list(argv), repo)
    assert result.code == 0, result.err
    observed[_command_path(argv)] = _written_types(before, _snapshot(repo))

    root = tmp_path_factory.mktemp("legacy-plans")
    project = make_project(root)
    use_legacy_planning_schema(project)
    seed_effort(project)
    project.create(
        record_type="score:milestone",
        subject="milestone",
        payload={"effort": "alpha", "ordinal": 1, "title": "Milestone"},
        body="## Outcome\n\nDeliver the phase.\n\n## Exit criteria\n\nAll checks pass.\n",
    )
    project.create(
        record_type="score:blueprint",
        subject="p1",
        payload={
            "phase": "p1",
            "effort": "alpha",
            "domain": "general",
            "requirements": ["R1"],
            "contract_sha256": "sha256:" + "a" * 64,
        },
        body=blueprint_scaffold(),
    )
    before = _snapshot(root)
    argv = ("plan", "migrate-template-v1")
    result = invoke("orchestra", list(argv), root)
    assert result.code == 0, result.err
    observed[_command_path(argv)] = _written_types(before, _snapshot(root))

    root = tmp_path_factory.mktemp("artifact-migration")
    project = make_project(root)
    seed_effort(project)
    artifact = root / ".orchestra" / "artifacts" / "p1" / "note.md"
    artifact.parent.mkdir(parents=True)
    artifact.write_text("# Note\n", encoding="utf-8")
    digest = compute_blueprint_contract_sha256(
        root, "R1: Keep historical pins.", [".orchestra/artifacts/p1/note.md"]
    )
    project.create(
        record_type="score:milestone",
        subject="planning-system",
        payload={"effort": "alpha", "ordinal": 1, "title": "Planning system"},
        body=(
            "## Goal\n\n# Planning System — Decisions\n\nKeep the design.\n\n"
            "## Exit criteria\n\nPinned.\n"
        ),
    )
    project.create(
        record_type="score:blueprint",
        subject="p1",
        payload={
            "phase": "p1",
            "effort": "alpha",
            "domain": "general",
            "requirements": ["R1"],
            "artifacts": [".orchestra/artifacts/p1/note.md"],
            "contract_sha256": digest,
            "template_version": 1,
        },
        body=(
            "## Contract\n\nR1: Keep historical pins.\n\n"
            "## Implementation Plan\n\nImport the pin.\n"
        ),
    )
    open_backend(project.store_path).backup()
    before = _snapshot(root)
    argv = ("plan", "migrate-artifacts", "--apply")
    result = invoke("orchestra", list(argv), root)
    assert result.code == 0, result.err
    observed[_command_path(argv)] = _written_types(before, _snapshot(root))
    project, repo, origin = milestone_world(tmp_path_factory.mktemp("milestone-run"))
    milestone_client = MilestonePulls(repo, origin)
    adapter = milestone_runner()
    before = _snapshot(repo)
    argv = ("deliver", "milestone", MILESTONE_SLUG, "--foreground")
    with pytest.MonkeyPatch.context() as patch:
        install_evidence(patch, milestone_client)
        patch.setattr(
            milestone,
            "run",
            partial(
                milestone.run,
                adapter_for=lambda spec: adapter,
                client_for=lambda root: milestone_client,
            ),
        )
        result = invoke("orchestra", list(argv), repo)
    assert result.code == 0, result.err
    written = _written_types(before, _snapshot(repo))
    assert "score:blueprint" in written and "conductor:merge-decision" in written
    observed[_command_path(argv)] = written | observed["deliver run"] | observed["plan write"]
    assert observed
    assert _problems(COMMAND_WRITES, observed) == []


def test_undeclared_write_fails(tmp_path_factory: pytest.TempPathFactory) -> None:
    case = next(case for case in _cases() if case.name == "task_land_blueprint_success")
    path = _command_path(case.argv)
    observed = _observe([case], tmp_path_factory)
    assert observed.get(path)
    omitted = sorted(observed[path])[0]
    assert omitted in COMMAND_WRITES.get(path, ()), f"{path} does not declare {omitted}"
    seeded = {path: tuple(kind for kind in COMMAND_WRITES[path] if kind != omitted)}
    assert _problems(seeded, observed) == [f"{path}: writes {omitted} but does not declare it"]


def _leaf_paths(parser: argparse.ArgumentParser, prefix: tuple[str, ...] = ()) -> Iterator[str]:
    groups = [
        action for action in parser._actions if isinstance(action, argparse._SubParsersAction)
    ]
    if not groups:
        yield " ".join(prefix)
        return
    for group in groups:
        for name, child in group.choices.items():
            yield from _leaf_paths(child, (*prefix, name))


def test_every_command_is_declared_or_read_only() -> None:
    leaves = set(_leaf_paths(build_parser()))
    declared = set(COMMAND_WRITES)
    groups = [
        declared,
        READ_ONLY,
        WRITES_ANY_RECORD_TYPE,
        WRITES_ONLY_ON_APPLY_AGAINST_LEGACY_EVIDENCE,
    ]
    both = sorted(
        {
            path
            for i, group in enumerate(groups)
            for other in groups[i + 1 :]
            for path in group & other
        }
    )
    covered = (
        declared | READ_ONLY | WRITES_ANY_RECORD_TYPE | WRITES_ONLY_ON_APPLY_AGAINST_LEGACY_EVIDENCE
    )
    uncovered = sorted(leaves - covered)
    unknown = sorted(covered - leaves)
    assert {"both": both, "uncovered": uncovered, "unknown": unknown} == {
        "both": [],
        "uncovered": [],
        "unknown": [],
    }


def test_failed_setup_step_fails_the_case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    failing = ("levels", "poll", "--run-id", "none")
    before = orchestra("seeded_before", "bare", 0, "levels", "poll", before=(failing,))
    with pytest.raises(AssertionError):
        prepare(before, tmp_path, monkeypatch)
    retried = orchestra("seeded_retry", "bare", 0, "levels", "poll", before=(("retry", *failing),))
    with pytest.raises(AssertionError):
        prepare(retried, tmp_path, monkeypatch)


def test_read_only_commands_write_no_records_in_any_case(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    observed = _observe(_cases(), tmp_path_factory)
    observed.update(_observe_repair_commands(tmp_path_factory.mktemp("repair-records")))
    observed.setdefault("close", set()).update(
        _observe_close_with_repair(tmp_path_factory.mktemp("close-repair"))
    )
    assert sorted(set(observed) & READ_ONLY) == []


STATICALLY_READ_ONLY_WITHOUT_A_CASE = frozenset(
    {
        "blueprint-hash",
        "dev doctor",
        "dev down",
        "dev logs",
        "dev reset",
        "dev status",
        "dev up",
        "plan check-outline",
        "plan review",
        "plan scaffold",
        "settings apply",
        "settings describe",
        "settings preview",
        "settings providers",
        "settings reset",
        "settings validate",
        "task resume",
        "verify attest emit",
        "verify claim add",
        "verify lint new-skips",
    }
)


def test_read_only_commands_without_a_case_are_the_statically_read_only_ones() -> None:
    leaves = set(_leaf_paths(build_parser()))
    exercised = {
        leaf
        for case in _cases()
        for leaf in leaves
        if list(case.argv[: len(leaf.split())]) == leaf.split()
    }
    assert READ_ONLY - exercised == STATICALLY_READ_ONLY_WITHOUT_A_CASE | {
        "coverage-map build",
        "coverage-map fetch",
        "test-times seed",
    }

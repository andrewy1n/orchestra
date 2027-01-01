"""Wait for a published head, then decide, merge and close it."""

from __future__ import annotations

import fcntl
import json
import re
from collections.abc import Callable, Collection, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from orchestra.canon.fields import record_optional_text
from orchestra.canon.project import Project
from orchestra.canon.sections import body_section
from orchestra.canon.types import JsonValue, Record
from orchestra.canon.workspace import Workspace
from orchestra.conductor.landing import gate, land
from orchestra.conductor.landing.github_evidence import actions_check_ids
from orchestra.conductor.landing.landing import (
    Landing,
    is_milestone_branch,
    latest_pull_request,
    update_milestone_branch,
)
from orchestra.conductor.landing.merge_decision import (
    MergeDecision,
    MergeReason,
    ReasonKind,
    decide_merge,
)
from orchestra.conductor.landing.merge_evidence import (
    CheckEvidence,
    EvidenceError,
    EvidenceSnapshot,
    ci_issues,
    collect_evidence,
)
from orchestra.conductor.landing.merge_request import read_merge_request, remove_merge_request
from orchestra.conductor.landing.repair_round import RepairFailure
from orchestra.conductor.landing.visual_report import find_visual_report
from orchestra.conductor.phases.progress.close import close_phase, pending_close
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.config.project_config import (
    DeliverSettings,
    ProjectConfig,
    load_project_config_at_revision,
)
from orchestra.score.planning.phase import current_phase_model
from orchestra.stage.deliver import prompts
from orchestra.stage.deliver.build_loop import resolve_files
from orchestra.stage.deliver.context import JobFailed, Run
from orchestra.stage.deliver.evidence import POST_MERGE_BASIS, post_merge_blockers
from orchestra.stage.deliver.finish import ClientFor, Delivered, finish
from orchestra.stage.deliver.job import merge_handoff, post_merge_marker, write_json
from orchestra.stage.deliver.progress import Progress
from orchestra.stage.deliver.verify_loop import OUTPUT_LIMIT, phase_verify_passed, repair, verify
from orchestra.stage.ingest import Commit, ingest_results
from orchestra.tools import Git, ToolError, pytest_output
from orchestra.tools.github import GitHubPullRequestDetails, GitHubRun, conclusion_passes

Clock = Callable[[], float]
Sleep = Callable[[float], None]
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_LOG_PREFIX = re.compile(r"^[^\t\n]*\t[^\t\n]*\t\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z ", re.MULTILINE)


@runtime_checkable
class MergeClient(Protocol):
    def pull_request_details(self, number: int) -> GitHubPullRequestDetails: ...
    def pull_request_body(self, number: int) -> str: ...
    def pull_request_state(self, number: int) -> tuple[str, str]: ...
    def rerun_failed_jobs(self, run_number: int) -> None: ...
    def failed_check_log(self, job_number: int) -> str: ...
    def squash_merge(self, number: int, expected_head: str) -> None: ...
    def merge_commit_sha(self, number: int) -> str: ...
    def workflow_runs(self, workflow: str, commit: str) -> tuple[GitHubRun, ...]: ...


def merge_client(client_for: ClientFor, root: Path) -> MergeClient:
    client = client_for(root)
    if not isinstance(client, MergeClient):
        raise JobFailed("the pull request client does not support merging")
    return client


@contextmanager
def repository_merge_lock(repo: Path) -> Generator[None]:
    with (Git(repo).common_dir() / "orchestra-merge.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _blocked(run: Run, landing: Landing, kind: ReasonKind, reason: str) -> Delivered:
    _record(
        run,
        MergeDecision(landing.head_sha or "", "blocked", (MergeReason(kind, reason),), False),
    )
    return Delivered(landing.url, False, reason)


def _request_for(directory: Path, head: str) -> bool:
    requested = read_merge_request(directory)
    if requested is not None and requested != head:
        remove_merge_request(directory, requested)
    return requested == head


def _record(run: Run, decision: MergeDecision) -> None:
    run.project.create(
        record_type="conductor:merge-decision",
        subject=run.phase,
        payload=decision.event_payload(run.phase, run.ready.phase.effort),
    )
    run.progress.event(
        f"merge decision at {decision.head[:12]}: {decision.decision}"
        + (
            ": " + "; ".join(reason.detail for reason in decision.reasons)
            if decision.reasons
            else ""
        )
    )


def _base(git: Git, pull: GitHubPullRequestDetails) -> tuple[tuple[str, ...], tuple[str, ...]]:
    if git.resolve(pull.base_sha) is None:
        git.text("fetch", "--no-tags", "origin", pull.base_branch)
    fork = git.merge_base(pull.head_sha, pull.base_sha)
    return git.changed_paths(fork, pull.head_sha), git.changed_paths(fork, pull.base_sha)


def needs_update(
    pull: GitHubPullRequestDetails,
    changed: tuple[str, ...],
    base_changed: tuple[str, ...],
) -> bool:
    return pull.mergeable == "CONFLICTING" or bool(set(changed).intersection(base_changed))


def _base_config(root: Path, pull: GitHubPullRequestDetails) -> ProjectConfig:
    git = Git(root)
    if git.resolve(pull.base_sha) is None:
        git.text("fetch", "--no-tags", "origin", pull.base_branch)
    return load_project_config_at_revision(root, pull.base_sha)


def _decision_at(
    run: Run,
    config: ProjectConfig,
    base_config: ProjectConfig,
    pull: GitHubPullRequestDetails,
    snapshot: EvidenceSnapshot,
    head: str,
    changed: tuple[str, ...],
    base_changed: tuple[str, ...],
    description: str,
) -> MergeDecision:
    tree = run.ready.place.worktree
    records = run.project.records()
    findings = post_merge_blockers(records)
    deviations = land.detect_contract_deviations(
        tree,
        records,
        run.phase,
        phase_repair_passes(records, run.phase),
        body_section(description, "Contract Deviations").splitlines(),
        project=run.project,
    )
    return decide_merge(
        head=head,
        terms=[
            *gate.gate_terms(run.project, run.phase, head_worktree=tree),
            *gate.merge_sign_off_terms(run.project, run.phase, head),
        ],
        snapshot=snapshot,
        pull_request=pull,
        changed_paths=changed,
        open_human_findings=findings,
        config=config,
        base_config=base_config,
        base_changed_paths=base_changed,
        contract_deviations=deviations,
        visual_report_head=head if find_visual_report(run.project, run.phase, head) else None,
    )


def _main_update(run: Run, git: Git, pull: GitHubPullRequestDetails) -> str | None:
    base = pull.base_branch
    if git.status_porcelain():
        return f"the phase worktree must be clean before merging {base}"
    if git.is_ancestor(pull.base_sha, "HEAD"):
        return f"GitHub reports a conflict with {base} already contained in the phase head"
    result = git.merge(pull.base_sha)
    if result.clean:
        return None
    if not result.unmerged:
        raise JobFailed(f"merging {base} failed: {result.output}")
    tree = run.ready.place.worktree
    job = prompts.base_job_name(base)
    prompt = prompts.resolve_prompt(tree, base, result.unmerged, (), from_base=True)
    try:
        stop = resolve_files(run, job, result.unmerged, prompt, run.role_route("repair"))
        if stop:
            return stop.text
        checked = git.run("diff", "--cached", "--check", "--", *result.unmerged)
        if checked.returncode:
            return (
                f"merge of {base} still has invalid changes: "
                + (checked.stdout or checked.stderr).strip()
            )
        git.text("commit", "--no-edit")
    except JobFailed as error:
        return str(error)
    finally:
        if git.resolve("MERGE_HEAD") is not None:
            git.text("merge", "--abort")
    return None


def _failed_tests_note(log: str) -> str:
    names = pytest_output.parse_failing_node_ids(_ANSI.sub("", _LOG_PREFIX.sub("", log)))
    if not names:
        return (
            "The CI log names no failed test. Reproduce the failure first. "
            "Change no code when it does not occur."
        )
    listed = "\n".join(f"- {name}" for name in names)
    return (
        f"Failed tests in the CI log:\n{listed}\n\n"
        "Run these tests first. Change no code when they pass."
    )


def _ci_failures(
    client: MergeClient,
    pull: GitHubPullRequestDetails,
    failures: tuple[CheckEvidence, ...],
    *,
    name_tests: bool,
) -> tuple[RepairFailure, ...]:
    reports: list[RepairFailure] = []
    for check in failures:
        ids = actions_check_ids(check, pull.url) if check.run_url else None
        if ids is None:
            raise JobFailed(f"CI log for required check {check.check.name!r} is unavailable")
        full_log = client.failed_check_log(ids[1])
        log = full_log[-OUTPUT_LIMIT:]
        summary = f"Required CI check {check.check.name} failed at {check.revision}"
        if check.run_url:
            summary += f" ({check.run_url})"
        if name_tests:
            summary += f"\n\n{_failed_tests_note(full_log)}"
        if log:
            summary += f"\n\n{log}"
        reports.append(
            RepairFailure(f"ci:{check.check.source}:{check.check.name}", "check", summary)
        )
    return tuple(reports)


def _rerun(
    run: Run,
    client: MergeClient,
    pull: GitHubPullRequestDetails,
    failures: tuple[CheckEvidence, ...],
    suites: Collection[str],
) -> bool:
    directory = run.progress.directory / "ci-reruns"
    directory.mkdir(exist_ok=True)
    marker = directory / pull.head_sha
    if marker.exists():
        return False
    ids = {
        found[0]
        for check in failures
        if check.run_url
        and (
            check.check.name in suites or phase_verify_passed(run, pull.head_sha, check.check.name)
        )
        and (found := actions_check_ids(check, pull.url)) is not None
    }
    if not ids:
        return False
    write_json(
        marker,
        {
            "failed_jobs": list[JsonValue](
                check.run_url
                for check in failures
                if check.run_url
                and (found := actions_check_ids(check, pull.url)) is not None
                and found[0] in ids
            )
        },
    )
    for number in sorted(ids):
        client.rerun_failed_jobs(number)
        summary = f"reran failed CI jobs in run {number} at {pull.head_sha}"
        run.progress.event(summary)
        run.progress.structured_event(
            "MERGE",
            summary,
            group="ci",
            scope=run.phase,
            fields={"head": pull.head_sha, "workflow_run": number},
        )
    return True


def _repair_changed_nothing(run: Run, head: str) -> bool:
    return any(
        done.outcome == "repaired"
        and done.base_revision == done.result_revision == head
        and any(name.startswith("ci:") for name in done.failure_fingerprints)
        for done in phase_repair_passes(run.project.records(), run.phase)
    )


def _waiting_for_rerun(directory: Path, head: str, snapshot: EvidenceSnapshot) -> bool:
    path = directory / "ci-reruns" / head
    if not path.exists():
        return False
    value: JsonValue = json.loads(path.read_text(encoding="utf-8"))
    jobs = value.get("failed_jobs") if isinstance(value, dict) else None
    if not isinstance(jobs, list):
        raise JobFailed(f"invalid CI rerun evidence in {path}")
    return any(check.state == "fail" and check.run_url in jobs for check in snapshot.results)


def complete_merge(
    project: Project,
    repo: Path,
    phase: str,
    settings: DeliverSettings,
    progress: Progress,
    client: MergeClient,
    pull: GitHubPullRequestDetails,
    *,
    cwd: Path,
    clock: Clock,
    sleep: Sleep,
    merge_timeout_s: int,
) -> Delivered:
    sha = client.merge_commit_sha(pull.number)
    _request_for(progress.directory, pull.head_sha)
    remove_merge_request(progress.directory, pull.head_sha)
    progress.event(f"{pull.url} merged as {sha}")
    progress.update_run(stage="close")
    if pending_close(project, repo, phase):
        result = close_phase(project, repo, phase, client, cwd=cwd)
        if not result.ready:
            return Delivered(pull.url, False, "; ".join((result.message, *result.refusals)), sha)
        progress.event(result.message)
    marker = post_merge_marker(progress.directory, sha)
    if marker.exists():
        return Delivered(pull.url, False, merge_commit=sha)
    if is_milestone_branch(pull.base_branch):
        if problem := update_milestone_branch(repo, pull.base_branch):
            return Delivered(pull.url, False, problem, sha)
    else:
        Git(repo).text("fetch", "--no-tags", "origin", pull.base_branch)
    config = load_project_config_at_revision(repo, sha)
    workflow = config.ci.workflows.get("post-merge")
    if workflow is None:
        raise JobFailed(f"{pull.url} merged as {sha}, but ci.workflows.post-merge is missing")
    deadline = clock() + merge_timeout_s
    progress.update_run(stage="post-merge")
    while True:
        workflows = client.workflow_runs(Path(workflow).name, sha)
        latest = max(workflows, key=lambda item: item.number, default=None)
        if latest is not None and latest.status == "completed":
            break
        remaining = deadline - clock()
        if remaining <= 0:
            return Delivered(
                pull.url, False, f"post-merge workflow timed out for merge commit {sha}", sha
            )
        sleep(min(settings.poll_interval_s, remaining))
    findings: list[Record] = []
    try:
        findings = ingest_results(project, repo, Commit(sha)).findings
    finally:
        if not findings and latest.conclusion and not conclusion_passes(latest.conclusion):
            _workflow_finding(project, phase, sha, latest, pull.base_branch)
    write_json(marker, {"findings": [finding["id"] for finding in findings]})
    progress.event(f"ingested post-merge evidence for {sha}")
    return Delivered(pull.url, False, merge_commit=sha)


def _workflow_finding(
    project: Project, phase: str, sha: str, workflow: GitHubRun, base: str
) -> None:
    basis = f"{POST_MERGE_BASIS}{workflow.number} at {sha}"
    if any(
        record_optional_text(record, "basis") == basis for record in project.list("tuner:finding")
    ):
        return
    claim = f"The post-merge workflow for {sha} concluded {workflow.conclusion}"
    current = current_phase_model(phase, project.records())
    if current is None:
        raise JobFailed(f"phase {phase!r} disappeared after the merge")
    project.create(
        record_type="tuner:finding",
        subject=phase,
        payload={
            "phase": phase,
            "effort": current.effort,
            "needs": "human",
            "basis": basis,
            "claim": claim,
            "invalidated_when": "a successful post-merge workflow verifies the repair",
        },
        body=f"## Evidence\n\n{claim}. See {basis}.\n\n"
        "## Consequence\n\nThe merged commit failed post-merge verification.\n\n"
        f"## Follow-up\n\nRepair the failure and verify the repair on {base}.",
    )


class _MergeLoop:
    def __init__(
        self,
        run: Run,
        workspace: Workspace,
        client_for: ClientFor,
        delivered: Delivered,
        *,
        cwd: Path,
        clock: Clock,
        sleep: Sleep,
    ) -> None:
        self.run_ctx = run
        self.workspace = workspace
        self.client_for = client_for
        self.delivered = delivered
        self.cwd = cwd
        self.clock = clock
        self.sleep = sleep
        self.place = run.ready.place
        self.git = Git(self.place.worktree)
        self.local_head = self.git.head()
        self.config = load_project_config_at_revision(self.place.worktree, self.local_head)
        self.client: MergeClient | None = None
        self.deadline = clock() + run.merge_timeout_s
        self.base_config: ProjectConfig | None = None
        self.base_sha = ""

    def _close_merged(self, pull: GitHubPullRequestDetails) -> Delivered:
        return complete_merge(
            self.run_ctx.project,
            self.place.repo,
            self.run_ctx.phase,
            self.run_ctx.settings,
            self.run_ctx.progress,
            merge_client(self.client_for, self.place.repo),
            pull,
            cwd=self.cwd,
            clock=self.clock,
            sleep=self.sleep,
            merge_timeout_s=self.run_ctx.merge_timeout_s,
        )

    def _load_base_config(self, pull: GitHubPullRequestDetails) -> ProjectConfig:
        if self.base_config is None or self.base_sha != pull.base_sha:
            self.base_config = _base_config(self.place.worktree, pull)
            self.base_sha = pull.base_sha
        return self.base_config

    def _poll_step(
        self, client: MergeClient
    ) -> (
        tuple[Landing, GitHubPullRequestDetails, str, ProjectConfig, tuple[CheckEvidence, ...]]
        | Delivered
        | None
    ):
        run = self.run_ctx
        run.progress.update_run(stage="ci", status="running", clear_waiting=True)
        landing = latest_pull_request(run.project.records(), run.phase)
        if landing is None or landing.head_sha is None:
            raise JobFailed("the Ready landing has no published pull request head")
        head = landing.head_sha
        pull = client.pull_request_details(landing.number)
        _request_for(
            run.progress.directory, pull.head_sha if pull.head_sha != head else self.git.head()
        )
        if pull.state == "MERGED":
            with repository_merge_lock(self.place.repo):
                return self._close_merged(pull)
        if pull.head_sha != head or self.git.head() != head:
            return _blocked(
                run,
                landing,
                "head-mismatch",
                f"pull request or worktree head changed from published head {head}",
            )
        if pull.state != "OPEN" or pull.is_draft:
            kind: ReasonKind = "draft" if pull.is_draft else "pull-request-closed"
            return _blocked(run, landing, kind, "the published pull request is closed or a Draft")
        base_config = self._load_base_config(pull)
        if base_config.merge_evidence_adapter is None:
            message = (
                f"merge_evidence.adapter is missing at base commit {pull.base_sha}; "
                f"{pull.url} stays open"
            )
            run.progress.event(message)
            return Delivered(landing.url, False, message)
        try:
            snapshot = collect_evidence(self.place.worktree, pull.url, base_config)
        except EvidenceError as error:
            return _blocked(run, landing, "ci-unreadable", str(error))
        if snapshot.head != head:
            _request_for(run.progress.directory, snapshot.head)
            return _blocked(
                run,
                landing,
                "head-mismatch",
                f"CI evidence covers {snapshot.head}, expected {head}",
            )
        issues = ci_issues(snapshot)
        unresolved = [issue for issue in issues if issue.kind in ("ci-unreadable", "ci-stale")]
        if unresolved:
            current = client.pull_request_details(landing.number)
            if current != pull:
                return None
            return _blocked(
                run, landing, unresolved[0].kind, "; ".join(issue.detail for issue in unresolved)
            )
        waiting = [issue.detail for issue in issues if issue.kind in ("ci-pending", "ci-missing")]
        if _waiting_for_rerun(run.progress.directory, head, snapshot):
            waiting.append("waiting for rerun results")
        if waiting:
            remaining = self.deadline - self.clock()
            if remaining <= 0:
                kind = (
                    "ci-missing"
                    if any(issue.kind == "ci-missing" for issue in issues)
                    else "ci-pending"
                )
                return _blocked(run, landing, kind, "CI timed out: " + "; ".join(waiting))
            run.progress.update_run(status="waiting", waiting_reason="; ".join(waiting))
            self.sleep(min(run.settings.poll_interval_s, remaining))
            return None
        failures = tuple(check for check in snapshot.results if check.state == "fail")
        if not failures and pull.mergeable == "UNKNOWN":
            remaining = self.deadline - self.clock()
            if remaining <= 0:
                return _blocked(
                    run,
                    landing,
                    "mergeability-unavailable",
                    "GitHub did not determine mergeability before timeout",
                )
            self.sleep(min(run.settings.poll_interval_s, remaining))
            return None
        return landing, pull, head, base_config, failures

    def _handle_failures(
        self,
        client: MergeClient,
        landing: Landing,
        pull: GitHubPullRequestDetails,
        failures: tuple[CheckEvidence, ...],
    ) -> tuple[Literal["continue", "finish", "stop"], str | None]:
        run = self.run_ctx
        if client.pull_request_details(landing.number) != pull:
            return "continue", None
        verification = self.config.verification
        in_ci = verification.full_suite == "ci"
        unchanged = (
            f"required CI checks failed at {pull.head_sha} and the repair made no changes: "
            + ", ".join(check.check.name for check in failures)
        )
        if in_ci and _repair_changed_nothing(run, pull.head_sha):
            return "stop", unchanged
        if _rerun(run, client, pull, failures, verification.suites if in_ci else ()):
            self.deadline = self.clock() + run.merge_timeout_s
            self.sleep(min(run.settings.poll_interval_s, run.merge_timeout_s))
            return "continue", None
        reports = _ci_failures(client, pull, failures, name_tests=in_ci)
        blocker = repair(run, None, failures=reports)
        if not blocker and in_ci and _repair_changed_nothing(run, pull.head_sha):
            return "stop", unchanged
        return "finish", blocker

    def _try_locked_merge(
        self,
        client: MergeClient,
        landing: Landing,
        pull: GitHubPullRequestDetails,
        head: str,
        base_config: ProjectConfig,
    ) -> Delivered | Literal["continue", "update-main"]:
        run = self.run_ctx
        run.progress.update_run(stage="merge")
        with repository_merge_lock(self.place.repo):
            latest = client.pull_request_details(landing.number)
            if latest.state == "MERGED":
                return self._close_merged(latest)
            if latest != pull:
                return "continue"
            try:
                snapshot = collect_evidence(self.place.worktree, pull.url, base_config)
            except EvidenceError as error:
                return _blocked(run, landing, "ci-unreadable", str(error))
            if snapshot.head != head or self.git.head() != head:
                _request_for(
                    run.progress.directory,
                    snapshot.head if snapshot.head != head else self.git.head(),
                )
                return _blocked(
                    run, landing, "head-mismatch", "head changed before the merge decision"
                )
            if ci_issues(snapshot):
                return "continue"
            changed, base_changed = _base(self.git, pull)
            if needs_update(pull, changed, base_changed):
                return "update-main"
            decision = _decision_at(
                run,
                self.config,
                base_config,
                pull,
                snapshot,
                head,
                changed,
                base_changed,
                client.pull_request_body(pull.number),
            )
            if self.git.status_porcelain():
                return _blocked(
                    run,
                    landing,
                    "phase-gate",
                    "the phase worktree must be clean before merging",
                )
            _record(run, decision)
            if decision.awaiting_sign_off:
                with merge_handoff(run.progress.directory):
                    run.progress.finish_run("done")
                return self.delivered
            if decision.decision == "blocked":
                return Delivered(
                    landing.url,
                    False,
                    "; ".join(reason.detail for reason in decision.reasons),
                )
            with merge_handoff(run.progress.directory):
                if decision.decision == "wait-for-human" and not _request_for(
                    run.progress.directory, head
                ):
                    run.progress.finish_run("done")
                    return self.delivered
                try:
                    client.squash_merge(pull.number, head)
                except ToolError:
                    current = client.pull_request_details(pull.number)
                    if current != pull:
                        return "continue"
                    raise
            return self._close_merged(pull)

    def _finish_round(self, head: str, blocker: str | None) -> Delivered | None:
        run = self.run_ctx
        if self.git.head() != head:
            _request_for(run.progress.directory, self.git.head())
        self.delivered = finish(run, self.workspace, self.client_for, blocker or verify(run))
        if self.delivered.blocked:
            return self.delivered
        self.config = load_project_config_at_revision(self.place.worktree, self.git.head())
        self.deadline = self.clock() + run.merge_timeout_s
        return None

    def run(self) -> Delivered:
        _request_for(self.run_ctx.progress.directory, self.local_head)
        if (
            not self.delivered.url
            or self.delivered.blocked
            or self.config.merge_evidence_adapter is None
        ):
            return self.delivered
        client = merge_client(self.client_for, self.place.worktree)
        self.deadline = self.clock() + self.run_ctx.merge_timeout_s
        while True:
            step = self._poll_step(client)
            if step is None:
                continue
            if isinstance(step, Delivered):
                return step
            landing, pull, head, base_config, failures = step
            if failures:
                action, blocker = self._handle_failures(client, landing, pull, failures)
                if action == "continue":
                    continue
                if action == "stop":
                    return _blocked(self.run_ctx, landing, "ci-failed", blocker or "")
            else:
                outcome = self._try_locked_merge(client, landing, pull, head, base_config)
                if isinstance(outcome, Delivered):
                    return outcome
                if outcome == "continue":
                    continue
                blocker = _main_update(self.run_ctx, self.git, pull)
                if blocker:
                    kind: ReasonKind = (
                        "conflicts" if pull.mergeable == "CONFLICTING" else "base-overlap"
                    )
                    return _blocked(self.run_ctx, landing, kind, blocker)
            if (done := self._finish_round(head, blocker)) is not None:
                return done


def merge_loop(
    run: Run,
    workspace: Workspace,
    client_for: ClientFor,
    delivered: Delivered,
    *,
    cwd: Path,
    clock: Clock,
    sleep: Sleep,
) -> Delivered:
    return _MergeLoop(
        run,
        workspace,
        client_for,
        delivered,
        cwd=cwd,
        clock=clock,
        sleep=sleep,
    ).run()


_REFRESH_ROUNDS = 3


def refresh_ready(
    run: Run,
    workspace: Workspace,
    client_for: ClientFor,
    delivered: Delivered,
) -> Delivered:
    if not delivered.url or delivered.blocked:
        return delivered
    place = run.ready.place
    git = Git(place.worktree)
    client = merge_client(client_for, place.worktree)
    landing = latest_pull_request(run.project.records(), run.phase)
    if landing is None or landing.head_sha is None:
        return delivered
    for _ in range(_REFRESH_ROUNDS):
        landing = latest_pull_request(run.project.records(), run.phase) or landing
        pull = client.pull_request_details(landing.number)
        changed, base_changed = _base(git, pull)
        if pull.state != "OPEN" or pull.is_draft or not needs_update(pull, changed, base_changed):
            return delivered
        blocker = _main_update(run, git, pull)
        if blocker:
            kind: ReasonKind = "conflicts" if pull.mergeable == "CONFLICTING" else "base-overlap"
            return _blocked(run, landing, kind, blocker)
        if git.head() != (landing.head_sha or ""):
            _request_for(run.progress.directory, git.head())
        delivered = finish(run, workspace, client_for, verify(run))
        if delivered.blocked:
            return delivered
    landing = latest_pull_request(run.project.records(), run.phase) or landing
    pull = client.pull_request_details(landing.number)
    changed, base_changed = _base(git, pull)
    if pull.state == "OPEN" and not pull.is_draft and needs_update(pull, changed, base_changed):
        kind = "conflicts" if pull.mergeable == "CONFLICTING" else "base-overlap"
        return _blocked(
            run,
            landing,
            kind,
            f"{pull.url} is still stale against {pull.base_branch} after three updates",
        )
    return delivered

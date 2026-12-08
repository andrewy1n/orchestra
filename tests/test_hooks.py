import io
import json
import re
from pathlib import Path
from typing import TypeGuard

import pytest
from canon_support import create, make_project, seed_effort
from conductor_support import CLOSE_PHASE as PHASE
from conductor_support import fake_gh_on_path, make_landed

from orchestra import cli
from orchestra.canon.project import Project
from orchestra.canon.validation import ValidationError
from orchestra.stage import hooks
from orchestra.views import render as views


@pytest.fixture(autouse=True)
def baseline_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHESTRA_BASELINE_DIR", str(tmp_path / "baselines"))
    monkeypatch.delenv("CANON_STORE", raising=False)


@pytest.fixture
def repo(tmp_path):
    project = make_project(tmp_path / "repo")
    seed_effort(project, "alpha")
    return project


def _is_json_object(value: object) -> TypeGuard[dict]:
    return isinstance(value, dict)


def _output(value: dict | None) -> dict:
    if value is None:
        raise AssertionError("hook output must be an object")
    return value


def run_hook(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
    *flags: str,
    stdin: object,
) -> tuple[int, dict | None]:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(stdin)))
    code = cli.main([command, *flags])
    out = capsys.readouterr().out
    if not out.strip():
        return code, None
    parsed: object = json.loads(out)
    if not _is_json_object(parsed):
        raise AssertionError("hook output must be an object")
    return code, parsed


def claude_input(repo, **extra):
    return {"cwd": str(repo.project_root), "session_id": "s1", **extra}


def corrupt_reference(repo: Project, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    errors = ["invalid reference: ghost-effort"]
    monkeypatch.setattr(Project, "validate", lambda _project: list(errors))
    return errors


def test_hook_start_claude_wraps_protocol_and_handoff_in_additional_context(
    repo, monkeypatch, capsys
):
    code, out = run_hook(monkeypatch, capsys, "hook-start", "--claude", stdin=claude_input(repo))
    out = _output(out)
    assert code == 0
    assert set(out) == {"hookSpecificOutput"}
    inner = out["hookSpecificOutput"]
    assert inner["hookEventName"] == "SessionStart"
    ctx = inner["additionalContext"]
    assert ctx.startswith(hooks.PROTOCOL)
    assert "# Project Handoff" in ctx
    assert "### Goal\n- **alpha**: Goal of alpha" in ctx


def test_hook_start_protocol_names_canon():
    text = hooks.PROTOCOL
    assert "v0.2" not in text
    assert "canon records" in text
    assert "orchestra handoff" in text
    assert "validate" in text


def test_hook_start_plain_mode_emits_additional_context_key(repo, monkeypatch, capsys):
    stdin = {"workspace_roots": [str(repo.project_root)], "conversation_id": "c1"}
    code, out = run_hook(monkeypatch, capsys, "hook-start", stdin=stdin)
    out = _output(out)
    assert code == 0
    assert set(out) == {"additional_context"}
    assert "# Project Handoff" in out["additional_context"]


def test_hook_start_does_not_inject_retired_constraints(repo, monkeypatch, capsys):
    with pytest.raises(ValidationError, match="score:constraint"):
        create(
            repo,
            "score:constraint",
            "stay-small",
            {"statement": "Keep it small", "applies_to": "all", "effort": "alpha"},
            body="## Basis\n\nWhy.",
        )
    add_constraint(repo, "stay-small", "Keep it small", "alpha")
    ctx = claude_context(repo, monkeypatch, capsys)
    assert "Active constraints:" not in ctx
    assert "Keep it small" not in ctx


def test_hook_start_without_store_exits_silently(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    empty = tmp_path / "empty"
    empty.mkdir()
    code, out = run_hook(
        monkeypatch, capsys, "hook-start", "--claude", stdin={"cwd": str(empty), "session_id": "s"}
    )
    assert (code, out) == (0, None)


def test_hook_stop_without_store_exits_silently(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    empty = tmp_path / "empty"
    empty.mkdir()
    code, out = run_hook(
        monkeypatch, capsys, "hook-stop", "--claude", stdin={"cwd": str(empty), "session_id": "s"}
    )
    assert (code, out) == (0, None)


def test_hook_stop_allows_a_valid_store(repo, monkeypatch, capsys):
    code, out = run_hook(monkeypatch, capsys, "hook-stop", "--claude", stdin=claude_input(repo))
    out = _output(out)
    assert (code, out) == (0, {})


def test_hook_stop_blocks_on_error_when_no_baseline_exists(repo, monkeypatch, capsys):
    corrupt_reference(repo, monkeypatch)
    code, out = run_hook(monkeypatch, capsys, "hook-stop", "--claude", stdin=claude_input(repo))
    out = _output(out)
    assert code == 0
    assert out["decision"] == "block"
    assert "ghost-effort" in out["reason"]


def test_baseline_write_failure_reports_warning_and_preserves_full_stop_check(
    repo: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    blocked = tmp_path / "baseline-file"
    blocked.write_text("not a directory")
    monkeypatch.setenv("ORCHESTRA_BASELINE_DIR", str(blocked))
    corrupt_reference(repo, monkeypatch)
    stdin = claude_input(repo)

    start = hooks.cmd_start(hooks.CLAUDE, stdin)

    assert "# Project Handoff" in _output(start)["hookSpecificOutput"]["additionalContext"]
    assert "Session baseline unavailable" in capsys.readouterr().err

    stop = hooks.cmd_stop(hooks.CLAUDE, stdin)

    assert _output(stop)["decision"] == "block"
    assert "ghost-effort" in _output(stop)["reason"]


def test_hook_stop_allows_errors_already_present_at_session_start(repo, monkeypatch, capsys):
    corrupt_reference(repo, monkeypatch)
    stdin = claude_input(repo)
    run_hook(monkeypatch, capsys, "hook-start", "--claude", stdin=stdin)
    code, out = run_hook(monkeypatch, capsys, "hook-stop", "--claude", stdin=stdin)
    out = _output(out)
    assert (code, out) == (0, {})


def test_hook_stop_blocks_only_on_errors_new_since_session_start(repo, monkeypatch, capsys):
    errors = corrupt_reference(repo, monkeypatch)
    stdin = claude_input(repo)
    monkeypatch.setattr(
        hooks,
        "_load_baseline",
        lambda _root, _data: {"invalid reference: ghost-effort"},
    )
    errors[:] = ["invalid reference: ghost-effort", "invalid reference: another-ghost"]
    _, out = run_hook(monkeypatch, capsys, "hook-stop", "--claude", stdin=stdin)
    out = _output(out)
    assert out["decision"] == "block"
    assert "another-ghost" in out["reason"]
    assert "ghost-effort" not in out["reason"]
    assert "already present when this session started" in out["reason"]


def test_hook_stop_ignores_stop_hook_active_loop(repo, monkeypatch, capsys):
    corrupt_reference(repo, monkeypatch)
    stdin = claude_input(repo, stop_hook_active=True)
    assert run_hook(monkeypatch, capsys, "hook-stop", "--claude", stdin=stdin) == (0, {})


def test_hook_stop_plain_mode_returns_followup_message(repo, monkeypatch, capsys):
    corrupt_reference(repo, monkeypatch)
    stdin = {
        "workspace_roots": [str(repo.project_root)],
        "conversation_id": "c1",
        "status": "completed",
        "loop_count": 0,
    }
    _, out = run_hook(monkeypatch, capsys, "hook-stop", stdin=stdin)
    out = _output(out)
    assert "ghost-effort" in out["followup_message"]


def test_hook_stop_plain_mode_skips_incomplete_session(repo, monkeypatch, capsys):
    corrupt_reference(repo, monkeypatch)
    stdin = {"workspace_roots": [str(repo.project_root)], "status": "aborted"}
    assert run_hook(monkeypatch, capsys, "hook-stop", stdin=stdin) == (0, {})


@pytest.mark.parametrize("loop_count", [None, "1"])
def test_hook_stop_plain_mode_rejects_malformed_loop_count(loop_count):
    with pytest.raises(TypeError):
        hooks.cmd_stop("plain", {"status": "completed", "loop_count": loop_count})


def test_hooks_never_write_records(repo, monkeypatch, capsys):
    def snapshot():
        return {
            str(p): p.read_bytes()
            for p in repo.store_path.rglob("*")
            if p.is_file() and "backups" not in p.parts and not p.name.endswith(("-wal", "-shm"))
        }

    before = snapshot()
    stdin = claude_input(repo)
    run_hook(monkeypatch, capsys, "hook-start", "--claude", stdin=stdin)
    run_hook(monkeypatch, capsys, "hook-stop", "--claude", stdin=stdin)
    assert snapshot() == before


HOOK_BUDGET = 9000
LIVE_ROLES = {
    "Goal",
    "Position",
    "In Progress",
    "Blocking Question",
    "Needs Human",
    "Unsigned Manual Check",
}
CROWD = (
    "alpha",
    "bravo",
    "charlie",
    "delta",
    "echo",
    "foxtrot",
    "golf",
    "hotel",
    "india",
    "juliet",
    "kilo",
    "lima",
)
ID_LINK = re.compile(r"\(id: \[|\.canon/records/|rec-[0-9a-f]{8}-[0-9a-f]{4}-")


def phase_of(slug):
    return "p1" if slug == "alpha" else f"{slug}-p1"


def add_effort(project, slug):
    if slug != "alpha":
        seed_effort(project, slug, phase=phase_of(slug))


def fill_effort(project, slug, tasks=4):
    subjects = []
    for n in range(tasks):
        subject = f"{slug}-task-{n}"
        item = create(
            project,
            "score:work-item",
            subject,
            {
                "title": f"Title of {slug} task {n}: " + "detail " * 20,
                "phase": phase_of(slug),
                "kind": "deliver",
                "assignee": "",
                "effort": slug,
            },
        )
        project.update(item["id"], transition="in_progress")
        subjects.append(subject)
    create(
        project,
        "tuner:finding",
        f"{slug}-needs-human",
        {
            "claim": f"Claim about {slug}: " + "risk " * 20,
            "basis": "b",
            "invalidated_when": "never",
            "effort": slug,
            "needs": "human",
        },
    )
    create(
        project,
        "tuner:check-run",
        f"{slug}-manual-check",
        {
            "phase": "p",
            "criterion_id": f"{slug}-manual-check",
            "revision": "r",
            "result": "pass",
            "effort": slug,
            "method": "manual",
            "signed_by": "",
        },
    )
    create(
        project,
        "conductor:proof-packet",
        f"{slug}-proof",
        {
            "phase": phase_of(slug),
            "effort": slug,
            "revision": "abc123",
            "base": "main",
            "kind": "demo",
        },
    )
    create(
        project,
        "composer:idea",
        f"{slug}-later-idea",
        {"effort": slug, "status": "open", "kind": "deliver"},
    )
    return [*subjects, f"{slug}-needs-human", f"{slug}-manual-check"]


def crowd_store(project):
    owned = {}
    for slug in CROWD:
        add_effort(project, slug)
        owned[slug] = fill_effort(project, slug)
    return owned


def add_constraint(project: Project, subject: str, statement: str, effort: str) -> None:
    create(
        project,
        "score:standing-constraint",
        subject,
        {"area": effort, "rule": statement, "check": "review"},
        body="## Basis\n\nWhy.",
    )


def close_effort(project: Project, slug: str) -> None:
    goal = project.resolve("score:effort", slug)
    project.supersede(goal["id"], payload={**goal["payload"], "status": "closed"})


def claude_context(repo, monkeypatch, capsys):
    _, out = run_hook(monkeypatch, capsys, "hook-start", "--claude", stdin=claude_input(repo))
    out = _output(out)
    return out["hookSpecificOutput"]["additionalContext"]


def plain_context(repo, monkeypatch, capsys):
    stdin = {"workspace_roots": [str(repo.project_root)], "conversation_id": "c1"}
    _, out = run_hook(monkeypatch, capsys, "hook-start", stdin=stdin)
    out = _output(out)
    return out["additional_context"]


def full_handoff(repo):
    return views.render_view(views.HANDOFF, views.load_records(repo))


def effort_sections(ctx):
    sections = {}
    current = None
    for line in ctx.splitlines():
        if line.startswith("## "):
            words = line[3:].split()
            current = words[0] if words else ""
            sections[current] = []
        elif current is not None:
            sections[current].append(line)
    return {name: "\n".join(lines) for name, lines in sections.items()}


def section_start(ctx, slug):
    match = re.search(rf"^## {re.escape(slug)}\b", ctx, re.M)
    return match.start() if match else None


def constraints_block(ctx):
    assert "Active constraints:" in ctx
    rest = ctx[ctx.index("Active constraints:") :]
    match = re.search(r"^## ", rest, re.M)
    return rest[: match.start()] if match else rest


def test_r1_start_context_fits_nine_thousand_chars_when_full_handoff_exceeds_ten_thousand(
    repo, monkeypatch, capsys
):
    crowd_store(repo)
    assert len(full_handoff(repo)) > 10000
    assert len(claude_context(repo, monkeypatch, capsys)) <= HOOK_BUDGET


def test_r2_start_context_begins_with_protocol_text(repo, monkeypatch, capsys):
    crowd_store(repo)
    assert claude_context(repo, monkeypatch, capsys).startswith(hooks.PROTOCOL)


def test_r3_standing_constraints_do_not_open_an_active_constraints_block(repo, monkeypatch, capsys):
    add_constraint(repo, "stay-small", "Keep it small", "alpha")
    add_effort(repo, "bravo")
    ctx = claude_context(repo, monkeypatch, capsys)
    assert "Active constraints:" not in ctx
    starts = [s for s in (section_start(ctx, slug) for slug in ("alpha", "bravo")) if s is not None]
    assert starts


def test_r4_standing_constraints_from_every_live_effort_stay_out_of_the_hook(
    repo, monkeypatch, capsys
):
    add_effort(repo, "bravo")
    add_effort(repo, "charlie")
    add_constraint(repo, "alpha-rule", "Alpha stays small", "alpha")
    add_constraint(repo, "bravo-rule", "Bravo stays fast", "bravo")
    add_constraint(repo, "charlie-rule", "Charlie stays typed", "charlie")
    ctx = claude_context(repo, monkeypatch, capsys)
    assert "Active constraints:" not in ctx
    assert "Alpha stays small" not in ctx
    assert "Bravo stays fast" not in ctx
    assert "Charlie stays typed" not in ctx


def test_r5_closing_an_effort_does_not_write_a_position(repo, monkeypatch, capsys):
    add_effort(repo, "bravo")
    add_constraint(repo, "alpha-rule", "Alpha stays small", "alpha")
    add_constraint(repo, "bravo-rule", "Bravo stays fast", "bravo")
    close_effort(repo, "bravo")
    with pytest.raises(Exception, match="score:position"):
        repo.resolve("score:position", "bravo")
    ctx = claude_context(repo, monkeypatch, capsys)
    assert "Goal of alpha" in ctx
    assert "Goal of bravo" not in ctx
    assert "Active constraints:" not in ctx


def test_r6_effort_sections_show_only_live_roles(repo, monkeypatch, capsys):
    fill_effort(repo, "alpha", tasks=1)
    with pytest.raises(ValidationError, match="score:continuity-question"):
        create(
            repo,
            "score:continuity-question",
            "alpha",
            {"owner": "human", "blocking": True, "scope": "alpha"},
        )
    ctx = claude_context(repo, monkeypatch, capsys)
    sections = effort_sections(ctx)
    headings = {
        line[4:].strip()
        for body in sections.values()
        for line in body.splitlines()
        if line.startswith("### ")
    }
    assert headings <= LIVE_ROLES
    assert headings == LIVE_ROLES - {"Position", "Blocking Question"}
    assert "### Blocking Question" not in sections["alpha"]
    assert "alpha-proof" not in sections["alpha"]
    assert "alpha-later-idea" not in sections["alpha"]


def test_r7_start_context_has_no_record_id_links(repo, monkeypatch, capsys):
    fill_effort(repo, "alpha")
    add_constraint(repo, "stay-small", "Keep it small", "alpha")
    ctx = claude_context(repo, monkeypatch, capsys)
    assert ID_LINK.search(ctx) is None


def test_r8_over_budget_start_context_omits_whole_effort_sections_only(repo, monkeypatch, capsys):
    owned = crowd_store(repo)
    ctx = claude_context(repo, monkeypatch, capsys)
    shown = effort_sections(ctx)
    included = [slug for slug in CROWD if slug in shown]
    omitted = [slug for slug in CROWD if slug not in shown]
    assert included
    assert omitted
    for slug in included:
        assert f"Goal of {slug}" in ctx
        assert [s for s in owned[slug] if s not in ctx] == []
    for slug in omitted:
        assert [s for s in owned[slug] if s in ctx] == []
        assert f"Goal of {slug}" not in ctx


def test_r9_each_omitted_effort_is_named_on_a_line_pointing_to_its_effort_handoff(
    repo, monkeypatch, capsys
):
    crowd_store(repo)
    ctx = claude_context(repo, monkeypatch, capsys)
    shown = effort_sections(ctx)
    omitted = [slug for slug in CROWD if slug not in shown]
    assert omitted
    lines = ctx.splitlines()
    for slug in omitted:
        pointers = [
            line
            for line in lines
            if re.search(rf"\b{re.escape(slug)}\b", line)
            and (
                f"orchestra handoff --effort {slug}" in line
                or "orchestra handoff --effort <slug>" in line
            )
        ]
        assert pointers, slug


def test_r10_effort_sections_follow_position_recorded_at_newest_first(
    tmp_path, monkeypatch, capsys
):
    project = make_project(tmp_path / "repo")
    stamps = iter(
        ("2026-01-02T00:00:00+00:00",) * 3
        + ("2026-01-01T00:00:00+00:00",) * 3
        + ("2026-01-03T00:00:00+00:00",) * 3
    )
    monkeypatch.setattr("orchestra.canon.record.now", lambda: next(stamps))
    for slug in ("alpha", "bravo", "charlie"):
        seed_effort(project, slug, phase=phase_of(slug))
    from orchestra.canon.record import now

    monkeypatch.setattr("orchestra.canon.record.now", now)
    monkeypatch.chdir(project.project_root)
    ctx = claude_context(project, monkeypatch, capsys)
    starts = [section_start(ctx, slug) for slug in ("alpha", "bravo", "charlie")]
    assert all(start is not None for start in starts)
    assert starts == sorted(start for start in starts if start is not None)


def test_r11_orchestra_handoff_keeps_every_effort_and_id_links_beyond_the_hook_budget(
    repo, monkeypatch, capsys
):
    crowd_store(repo)
    monkeypatch.chdir(repo.project_root)
    assert cli.main(["handoff"]) == 0
    text = capsys.readouterr().out
    assert len(text) > 10000
    assert all(section_start(text, slug) is not None for slug in CROWD)
    assert ID_LINK.search(text)
    assert "### Latest Proof" in text
    assert "### Backlog" in text


def test_r12_plain_start_context_matches_claude_budget_and_content(repo, monkeypatch, capsys):
    crowd_store(repo)
    claude = claude_context(repo, monkeypatch, capsys)
    plain = plain_context(repo, monkeypatch, capsys)
    assert plain == claude
    assert len(plain) <= HOOK_BUDGET
    assert ID_LINK.search(plain) is None


@pytest.mark.parametrize("command", ["hook-start", "hook-stop"])
@pytest.mark.parametrize("raw", ["{", "[]", "null"])
def test_malformed_hook_input(
    command: str,
    raw: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO(raw))
    assert cli.main([command, "--claude"]) == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert "hook input" in captured.err


def test_session_start_closes_merged_phases(tmp_path, monkeypatch):
    landed = make_landed(tmp_path, shared_repo=True)
    fake_gh_on_path(tmp_path / "bin", monkeypatch, landed, "MERGED")

    out = _output(hooks.cmd_start(hooks.CLAUDE, {"cwd": str(landed.repo)}))

    context = out["hookSpecificOutput"]["additionalContext"]
    assert f"Closed phase {PHASE}" in context
    assert not landed.phase_tree.exists()
    assert landed.project.resolve("score:phase", PHASE)["lifecycle_state"] == "done"


def test_session_start_names_unmet_milestone_criteria(tmp_path, monkeypatch):
    landed = make_landed(tmp_path, shared_repo=True)
    create(
        landed.project,
        "score:milestone",
        "ship",
        {"title": "Ship", "ordinal": 1, "effort": "alpha"},
        "## Outcome\n\no\n\n## Exit criteria\n\n- The thing ships.\n",
    )
    phase = landed.project.resolve("score:phase", PHASE)
    landed.project.update(
        phase["id"],
        payload={"title": "Phase one", "ordinal": 1, "effort": "alpha", "milestone": "ship"},
    )
    fake_gh_on_path(tmp_path / "bin", monkeypatch, landed, "MERGED")

    out = _output(hooks.cmd_start(hooks.CLAUDE, {"cwd": str(landed.repo)}))

    context = out["hookSpecificOutput"]["additionalContext"]
    assert "Milestone ship has unmet exit criteria: The thing ships." in context


def test_session_start_leaves_an_unmerged_phase_alone(tmp_path, monkeypatch):
    landed = make_landed(tmp_path, shared_repo=True)
    fake_gh_on_path(tmp_path / "bin", monkeypatch, landed, "OPEN")

    out = _output(hooks.cmd_start(hooks.CLAUDE, {"cwd": str(landed.repo)}))

    assert "Closed phase" not in out["hookSpecificOutput"]["additionalContext"]
    assert landed.phase_tree.is_dir()


def test_session_start_survives_a_failed_close_sweep(tmp_path, monkeypatch):
    landed = make_landed(tmp_path, shared_repo=True)
    fake_gh_on_path(tmp_path / "bin", monkeypatch, landed, "MERGED", fail=True)

    out = _output(hooks.cmd_start(hooks.CLAUDE, {"cwd": str(landed.repo)}))

    context = out["hookSpecificOutput"]["additionalContext"]
    assert "Close sweep failed: p1: gh exited with code 1" in context
    assert "# Project Handoff" in context
    assert landed.phase_tree.is_dir()


class _NoBackup:
    def backup_due(self, _age: object) -> bool:
        return False


def test_session_start_keeps_the_worktree_it_runs_in(tmp_path, monkeypatch):
    landed = make_landed(tmp_path, shared_repo=True)
    monkeypatch.setattr(hooks, "_open_project", lambda _root, _access: landed.project)
    monkeypatch.setattr(hooks, "open_backend", lambda _path: _NoBackup())
    fake_gh_on_path(tmp_path / "bin", monkeypatch, landed, "MERGED")

    out = _output(hooks.cmd_start(hooks.CLAUDE, {"cwd": str(landed.phase_tree)}))

    context = out["hookSpecificOutput"]["additionalContext"]
    assert landed.phase_tree.is_dir()
    assert "Closed phase" not in context
    assert "current directory" in context

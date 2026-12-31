import io
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Literal, TypeGuard

import pytest
from canon_support import create, make_project, seed_effort
from conductor_support import CLOSE_PHASE as PHASE
from conductor_support import fake_gh_on_path, make_landed

from orchestra import cli
from orchestra.canon import sqlite_backend
from orchestra.canon.backend import open_backend
from orchestra.canon.project import Project, open_store
from orchestra.canon.record import base_record
from orchestra.canon.revision import with_revision
from orchestra.canon.transfer import export_ops, import_ops
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.validation import ValidationError
from orchestra.stage import hooks
from orchestra.views import render as views
from scripts.benchmark_cli import build_fixture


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
    calls = 0

    def validate(_project: Project) -> list[str]:
        nonlocal calls
        calls += 1
        return ["invalid reference: ghost-effort"]

    monkeypatch.setattr(Project, "validate", validate)
    stdin = claude_input(repo)

    start = hooks.cmd_start(hooks.CLAUDE, stdin)

    assert "# Project Handoff" in _output(start)["hookSpecificOutput"]["additionalContext"]
    assert "Session baseline unavailable" in capsys.readouterr().err

    stop = hooks.cmd_stop(hooks.CLAUDE, stdin)

    assert calls == 1
    assert _output(stop)["decision"] == "block"
    assert "ghost-effort" in _output(stop)["reason"]


def test_hook_stop_allows_errors_already_present_at_session_start(
    repo: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = open_backend(repo.store_path)
    area = create(repo, "composer:area", "invalid", {"title": "Invalid"})
    store.write_record({**area, "payload": {}}, expected_revision=area["revision"])
    stdin = claude_input(repo)
    assert hooks.cmd_start(hooks.CLAUDE, stdin) is not None
    assert repo.validate()
    monkeypatch.setattr(Project, "validate", _unexpected_full_validation)
    assert hooks.cmd_stop(hooks.CLAUDE, stdin) == {}


def _unexpected_full_validation(_project: Project) -> list[str]:
    pytest.fail("unexpected full validation")


@pytest.mark.parametrize("baseline_kind", ["missing", "old", "no-token", "ahead"])
def test_hook_stop_uses_full_validation_when_baseline_token_is_unusable(
    repo: Project, monkeypatch: pytest.MonkeyPatch, baseline_kind: str
) -> None:
    stdin = claude_input(repo)
    path = hooks.baseline_path(repo.project_root, stdin)
    assert path is not None
    path.parent.mkdir()
    token = repo.change_token()
    if baseline_kind == "old":
        path.write_text(json.dumps(["old error"]))
    elif baseline_kind == "no-token":
        path.write_text(json.dumps({"errors": ["old error"]}))
    elif baseline_kind == "ahead":
        token = token[:32] + f"{int(token[32:], 16) + 1:032x}"
        path.write_text(json.dumps({"token": token, "errors": ["old error"]}))
    calls = 0

    def validate(_project: Project) -> list[str]:
        nonlocal calls
        calls += 1
        return ["old error", "new error"]

    monkeypatch.setattr(Project, "validate", validate)
    stop = hooks.cmd_stop(hooks.CLAUDE, stdin)
    assert calls == 1
    assert stop is not None and stop["decision"] == "block"
    reason = stop["reason"]
    assert isinstance(reason, str) and "new error" in reason
    assert ("old error" in reason) == (baseline_kind == "missing")


def test_hook_stop_runs_full_validation_after_import(
    repo: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = make_project(tmp_path / "import-target")
    stdin = claude_input(target)
    assert hooks.cmd_start(hooks.CLAUDE, stdin) is not None
    token = target.change_token()
    assert hooks._load_baseline(target.project_root, stdin) == (token, set())

    source_store = open_backend(repo.store_path)
    area = create(repo, "composer:area", "imported", {"title": "Imported"})
    source_store.write_record({**area, "payload": {}}, expected_revision=area["revision"])
    stream = io.StringIO()
    assert export_ops(source_store, stream) > 0
    stream.seek(0)
    assert import_ops(open_backend(target.store_path), stream) > 0
    assert target.change_token()[:32] != token[:32]
    validate = Project.validate
    calls = 0

    def counted_validate(project: Project) -> list[str]:
        nonlocal calls
        calls += 1
        return validate(project)

    monkeypatch.setattr(Project, "validate", counted_validate)
    stop = hooks.cmd_stop(hooks.CLAUDE, stdin)
    assert calls == 1
    assert stop is not None and stop["decision"] == "block"
    assert f"{area['id']}: missing payload field 'title'" in str(stop["reason"])

    second = claude_input(target, session_id="s2")
    assert hooks.cmd_start(hooks.CLAUDE, second) is not None
    assert hooks._load_baseline(target.project_root, second) == (
        target.change_token(),
        set(validate(target)),
    )
    assert hooks.cmd_stop(hooks.CLAUDE, second) == {}
    assert calls == 1


def test_snapshot_write_failure_preserves_session_baseline(
    repo: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_json = hooks._write_json

    def write_baseline_only(path: Path, value: JsonObject) -> None:
        if path.name.startswith("validation-"):
            raise OSError("snapshot write failed")
        write_json(path, value)

    monkeypatch.setattr(hooks, "_write_json", write_baseline_only)
    stdin = claude_input(repo)
    assert hooks.cmd_start(hooks.CLAUDE, stdin) is not None
    assert "Validation snapshot unavailable: snapshot write failed" in capsys.readouterr().err
    assert hooks._load_baseline(repo.project_root, stdin) == (repo.change_token(), set())

    monkeypatch.setattr(Project, "validate", _unexpected_full_validation)
    assert hooks.cmd_stop(hooks.CLAUDE, stdin) == {}


def test_hook_start_refreshes_snapshot_and_drops_resolved_errors(
    repo: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = open_backend(repo.store_path)
    area = create(repo, "composer:area", "changed", {"title": "Changed"})
    invalid = store.write_record({**area, "payload": {}}, expected_revision=area["revision"])
    expected = f"{area['id']}: missing payload field 'title'"
    first = claude_input(repo)
    assert hooks.cmd_start(hooks.CLAUDE, first) is not None
    assert hooks._load_baseline(repo.project_root, first) == (repo.change_token(), {expected})
    store.write_record(area, expected_revision=invalid["revision"])

    def unexpected_snapshot(_project: Project) -> None:
        pytest.fail("unexpected full validation snapshot")

    monkeypatch.setattr(Project, "validation_snapshot", unexpected_snapshot)
    monkeypatch.setattr(Project, "validate", _unexpected_full_validation)
    second = claude_input(repo, session_id="s2")
    assert hooks.cmd_start(hooks.CLAUDE, second) is not None
    assert hooks._load_baseline(repo.project_root, second) == (repo.change_token(), set())
    assert hooks.cmd_stop(hooks.CLAUDE, second) == {}


def test_hook_stop_blocks_only_on_errors_new_since_session_start(repo, monkeypatch, capsys):
    errors = corrupt_reference(repo, monkeypatch)
    stdin = claude_input(repo)
    monkeypatch.setattr(
        hooks,
        "_load_baseline",
        lambda _root, _data: (None, {"invalid reference: ghost-effort"}),
    )
    errors[:] = ["invalid reference: ghost-effort", "invalid reference: another-ghost"]
    _, out = run_hook(monkeypatch, capsys, "hook-stop", "--claude", stdin=stdin)
    out = _output(out)
    assert out["decision"] == "block"
    assert "another-ghost" in out["reason"]
    assert "ghost-effort" not in out["reason"]
    assert "already present when this session started" in out["reason"]


@pytest.mark.parametrize("entry_point", ["project", "hook"])
def test_incremental_matches_full_validation_after_store_mutations(
    repo: Project, entry_point: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = open_backend(repo.store_path)
    phase = repo.resolve("score:phase", "p1")
    first = create(repo, "composer:area", "first", {"title": "First"})
    replacement = create(repo, "composer:area", "replacement", {"title": "Replacement"})
    retired = create(
        repo,
        "composer:area",
        "retired",
        {"title": "Retired", "status": "retired", "replaced_by": "replacement"},
    )
    placement = create(repo, "composer:placement", "alpha", {"area": "replacement"})
    malformed = create(repo, "composer:area", "malformed", {"title": "Malformed"})
    idea = create(
        repo, "composer:idea", "idea", {"status": "open", "kind": "deliver", "area": "first"}
    )
    prior = create(repo, "composer:area", "prior", {"title": "Prior"})
    store.write_record(
        {**prior, "lifecycle_state": "superseded"}, expected_revision=prior["revision"]
    )
    successor = store.create_record(
        {**prior, "id": store.new_id(), "relationships": {"supersedes": [prior["id"]]}}
    )
    effort = repo.resolve("score:effort", "alpha")
    store.write_record({**phase, "body": ""}, expected_revision=phase["revision"])
    review_payload: JsonObject = {
        "effort": "alpha",
        "phase": "p1",
        "step": "spec",
        "reviewed_artifact": phase["id"],
        "reviewed_revision": phase["revision"],
        "input_fingerprint": "fingerprint",
        "authority": "explicit-delegation",
        "basis": "Operator review",
    }
    review = store.create_record(
        base_record(
            repo.schemas().types["score:step-review"],
            subject="review",
            payload=review_payload,
            record_id=store.new_id(),
        )
    )
    store.archive_history(review)
    dependent_review = store.create_record(
        {
            **review,
            "id": store.new_id(),
            "subject": "dependent",
            "payload": {**review_payload, "source_reviews": [review["id"]]},
        }
    )
    store.archive_history(dependent_review)

    baseline = set(repo.validate())
    snapshot = repo.validation_snapshot()
    assert {error for bucket in snapshot.errors.values() for error in bucket} == baseline
    assert any("missing required section" in error for error in baseline)
    stdin = claude_input(repo)
    token = repo.change_token()
    if entry_point == "hook":
        hooks.cmd_start(hooks.CLAUDE, stdin)

    store.write_record(
        {
            **idea,
            "payload": {"status": "open", "labels": ["flake", "unknown-label"], "area": "ghost"},
        },
        expected_revision=idea["revision"],
    )
    store.write_record(
        {**malformed, "payload": ["invalid"]},  # pyright: ignore[reportArgumentType]  # Exercise a malformed stored payload.
        expected_revision=malformed["revision"],
    )
    store.write_record(
        {
            **replacement,
            "payload": {"title": "Replacement", "status": "retired", "replaced_by": "first"},
            "relationships": {"supersedes": [first["id"]]},
        },
        expected_revision=replacement["revision"],
    )
    store.delete_record(effort["record_type"], effort["id"])
    store.delete_record(successor["record_type"], successor["id"])
    store.delete_record(review["record_type"], review["id"])
    event = store.create_record(
        {
            **review,
            "id": store.new_id(),
            "relationships": {"corrects": [review["id"]]},
        }
    )
    for _ in range(2):
        correcting = store.create_record(
            {
                **dependent_review,
                "id": store.new_id(),
                "relationships": {"corrects": [dependent_review["id"]]},
            }
        )
        store.archive_history(correcting)
    orphan = with_revision({**prior, "id": store.new_id(), "subject": "orphan"})
    store.import_record(orphan)
    duplicate = store.create_record({**first, "id": store.new_id()})
    store.write_record(
        {**first, "lifecycle_state": "superseded"}, expected_revision=first["revision"]
    )
    store.create_record(
        {**duplicate, "id": store.new_id(), "relationships": {"supersedes": [first["id"]]}}
    )

    full_delta = set(repo.validate()) - baseline
    for owner, message in (
        (malformed, "payload must be an object"),
        (idea, "open idea label flake is refused"),
        (idea, "got 'unknown-label'"),
        (idea, "no composer:area record with subject 'ghost'"),
        (phase, "no score:effort record with subject 'alpha'"),
        (retired, "replaced_by names area replacement, which is retired"),
        (placement, "area replacement is retired; use first"),
        (replacement, "area replacement is still used by composer:placement alpha"),
        (first, "requires exactly one same-type successor, found 2"),
        (replacement, "breaks subject continuity"),
        (prior, "requires exactly one same-type successor, found 0"),
        (dependent_review, f"no score:step-review record with id {review['id']!r}"),
        (event, "event record missing create audit snapshot"),
        (event, f"corrects target {review['id']} missing"),
        (dependent_review, "requires exactly one correcting successor, found 2"),
        (orphan, "materialized record has no op chain"),
    ):
        assert any(error.startswith(owner["id"]) and message in error for error in full_delta)
    assert any(error.startswith("multiple active composer:area") for error in full_delta)

    if entry_point == "project":
        grouped = repo.validation_snapshot().errors
        assert {error for bucket in grouped.values() for error in bucket} == set(repo.validate())
        assert grouped[("composer:area", "first")]
        incremental = repo.validate_incremental(token)
        assert incremental is not None
        assert incremental.token == repo.change_token()
        assert {
            error for bucket in incremental.errors.values() for error in bucket
        } - baseline == full_delta
        refreshed = {**snapshot.errors, **incremental.errors}
        assert {owner: set(bucket) for owner, bucket in refreshed.items() if bucket} == {
            owner: set(bucket) for owner, bucket in grouped.items()
        }
        assert incremental.errors[review["id"]] == []
        assert incremental.errors[("composer:area", "first")]
        assert any(
            "requires exactly one correcting successor" in error
            for error in incremental.errors[dependent_review["id"]]
        )
        return

    monkeypatch.setattr(Project, "validate", _unexpected_full_validation)
    result = hooks.cmd_stop(hooks.CLAUDE, stdin)
    assert result is not None and result["decision"] == "block"
    reason = result["reason"]
    assert isinstance(reason, str)
    heading, reported, *_ = reason.split("\n\n")
    assert heading == "Session-end store check failed:"
    assert set(reported.splitlines()) == full_delta


def test_project_incremental_clears_errors_on_an_old_referent(repo: Project) -> None:
    store = open_backend(repo.store_path)
    replacement = create(repo, "composer:area", "replacement", {"title": "Replacement"})
    area = create(repo, "composer:area", "old", {"title": "Old"})
    placement = create(repo, "composer:placement", "alpha", {"area": "old"})
    store.write_record(
        {**area, "payload": {"title": "Old", "status": "retired", "replaced_by": "replacement"}},
        expected_revision=area["revision"],
    )
    token = repo.change_token()
    assert any(f"{area['id']}: area old is still used" in error for error in repo.validate())
    store.write_record(
        {**placement, "payload": {"area": replacement["subject"]}},
        expected_revision=placement["revision"],
    )

    delta = repo.validate_incremental(token)
    assert delta is not None
    assert delta.errors[area["id"]] == []
    assert delta.errors[placement["id"]] == []


def test_project_incremental_reports_a_non_string_relationship_target(repo: Project) -> None:
    store = open_backend(repo.store_path)
    area = create(repo, "composer:area", "first", {"title": "First"})
    other = create(repo, "composer:area", "other", {"title": "Other"})
    baseline = set(repo.validate())
    token = repo.change_token()
    store.write_record(
        {**other, "relationships": {"supersedes": [area["id"], 7]}},  # pyright: ignore[reportArgumentType]  # Exercise a malformed stored relationship.
        expected_revision=other["revision"],
    )

    delta = repo.validate_incremental(token)

    assert delta is not None
    reported = {error for bucket in delta.errors.values() for error in bucket}
    assert reported - baseline == set(repo.validate()) - baseline


def test_project_incremental_reports_an_unarchived_audit_snapshot(repo: Project) -> None:
    store = open_backend(repo.store_path)
    phase = repo.resolve("score:phase", "p1")
    review = store.create_record(
        base_record(
            repo.schemas().types["score:step-review"],
            subject="review",
            payload={
                "effort": "alpha",
                "phase": "p1",
                "step": "spec",
                "reviewed_artifact": phase["id"],
                "reviewed_revision": phase["revision"],
                "input_fingerprint": "fingerprint",
                "authority": "explicit-delegation",
                "basis": "Operator review",
            },
            record_id=store.new_id(),
        )
    )
    store.archive_history(review)
    baseline = set(repo.validate())
    token = repo.change_token()
    store.delete_history_snapshot(review["record_type"], review["id"], review["revision"])
    assert repo.change_token() == token
    store.write_record({**review, "body": "touched"}, expected_revision=review["revision"])

    assert repo.change_token() != token
    delta = repo.validate_incremental(token)

    assert delta is not None
    reported = {error for bucket in delta.errors.values() for error in bucket}
    assert reported - baseline == set(repo.validate()) - baseline
    assert any("missing create audit snapshot" in error for error in reported)


def test_project_incremental_clears_retired_area_use_after_deleting_referrer(
    repo: Project,
) -> None:
    store = open_backend(repo.store_path)
    create(repo, "composer:area", "replacement", {"title": "Replacement"})
    area = store.create_record(
        base_record(
            repo.schemas().types["composer:area"],
            subject="",
            payload={"title": "Area", "status": "retired", "replaced_by": "replacement"},
            record_id=store.new_id(),
        )
    )
    placement = store.create_record(
        base_record(
            repo.schemas().types["composer:placement"],
            subject="alpha",
            payload={"area": ""},
            record_id=store.new_id(),
        )
    )
    snapshot = repo.validation_snapshot()
    assert any("is still used" in error for error in snapshot.errors[area["id"]])

    store.delete_record(placement["record_type"], placement["id"])

    delta = repo.validate_incremental(snapshot.token)
    assert delta is not None
    refreshed = {**snapshot.errors, **delta.errors}
    assert {owner: errors for owner, errors in refreshed.items() if errors} == (
        repo.validation_snapshot().errors
    )


def test_project_incremental_rejects_unusable_tokens(repo: Project) -> None:
    token = repo.change_token()
    ahead = token[:32] + f"{int(token[32:], 16) + 1:032x}"
    foreign = f"{int(token[:32], 16) ^ 1:032x}" + token[32:]
    for unusable in (None, "", "z" * 64, ahead, foreign):
        assert repo.validate_incremental(unusable) is None
    history = open_backend(repo.store_path).history_mark()
    delta = repo.validate_incremental(token, None, history)
    assert delta is not None
    assert delta.token == token and delta.errors == {}


@pytest.mark.parametrize("entry_point", ["project", "hook"])
def test_hook_stop_real_shape_read_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry_point: str
) -> None:
    real_shape = os.environ.get("ORCHESTRA_BENCHMARK_HOOK_STOP") == "1"
    fixture = build_fixture(tmp_path / "benchmark", real_shape=real_shape)
    assert fixture.records > 64
    project = open_store(fixture.root)
    area = create(project, "composer:area", "benchmark-area", {"title": "Benchmark"})
    stdin = claude_input(project)
    token = project.change_token()
    history = open_backend(project.store_path).history_mark()
    if entry_point == "hook":
        hooks._save_baseline(project, fixture.root, stdin)
        baseline_path = hooks.baseline_path(fixture.root, stdin)
        assert baseline_path is not None and baseline_path.is_file()
    open_backend(project.store_path).write_record(
        {**area, "payload": {}}, expected_revision=area["revision"]
    )

    statements: list[str] = []
    visits = 0
    connect = sqlite3.connect
    checked_record = sqlite_backend._checked_record

    def traced_connect(
        database: str | Path,
        *,
        uri: bool = False,
        timeout: float = 5,
        isolation_level: Literal["DEFERRED", "IMMEDIATE", "EXCLUSIVE"] | None = "DEFERRED",
    ) -> sqlite3.Connection:
        connection = connect(database, uri=uri, timeout=timeout, isolation_level=isolation_level)
        connection.set_trace_callback(statements.append)
        return connection

    def counted_record(raw: str) -> Record:
        nonlocal visits
        visits += 1
        return checked_record(raw)

    monkeypatch.setattr(sqlite3, "connect", traced_connect)
    monkeypatch.setattr(sqlite_backend, "_checked_record", counted_record)

    expected = f"{area['id']}: missing payload field 'title'"
    if entry_point == "project":
        delta = project.validate_incremental(token, None, history)
        assert delta is not None and expected in delta.errors[area["id"]]
    else:
        result = hooks.cmd_stop(hooks.CLAUDE, stdin)
        assert result is not None and result["decision"] == "block"
        assert expected in str(result["reason"])
    assert visits <= 64 and len(statements) <= 64, (visits, len(statements))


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
    assert headings == LIVE_ROLES - {"Blocking Question"}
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


def test_r10_effort_sections_follow_the_newest_phase_record_first(tmp_path, monkeypatch, capsys):
    project = make_project(tmp_path / "repo")
    stamps = iter(
        ("2026-01-02T00:00:00+00:00",) * 2
        + ("2026-01-01T00:00:00+00:00",) * 2
        + ("2026-01-03T00:00:00+00:00",) * 2
    )
    monkeypatch.setattr("orchestra.canon.record.now", lambda: next(stamps))
    for slug in ("alpha", "bravo", "charlie"):
        seed_effort(project, slug, phase=phase_of(slug))
    from orchestra.canon.record import now

    monkeypatch.setattr("orchestra.canon.record.now", now)
    monkeypatch.chdir(project.project_root)
    ctx = claude_context(project, monkeypatch, capsys)
    starts = [section_start(ctx, slug) for slug in ("charlie", "alpha", "bravo")]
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
        "## Goal\n\no\n\n## Exit criteria\n\n- The thing ships.\n",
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
    def sync(self) -> bool:
        return False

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


def _delta(repo: Project, baseline: set[str]) -> set[str]:
    return set(repo.validate()) - baseline


def test_hook_stop_reports_an_audit_snapshot_with_no_live_record(
    repo: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = open_backend(repo.store_path)
    area = create(repo, "composer:area", "kept", {"title": "Kept"})
    stdin = claude_input(repo)
    hooks.cmd_start(hooks.CLAUDE, stdin)
    baseline = set(repo.validate())
    token = repo.change_token()

    store.archive_history(with_revision({**area, "id": store.new_id(), "subject": "gone"}))

    assert repo.change_token() == token
    expected = _delta(repo, baseline)
    assert any("history snapshot has no live record" in error for error in expected)
    monkeypatch.setattr(Project, "validate", _unexpected_full_validation)
    result = hooks.cmd_stop(hooks.CLAUDE, stdin)
    assert result is not None and result["decision"] == "block"
    reason = result["reason"]
    assert isinstance(reason, str)
    assert set(reason.split("\n\n")[1].splitlines()) == expected


def test_hook_stop_runs_a_full_validation_for_a_baseline_without_a_history_mark(
    repo: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    stdin = claude_input(repo)
    hooks.cmd_start(hooks.CLAUDE, stdin)
    path = hooks.baseline_path(repo.project_root, stdin)
    assert path is not None
    saved = json.loads(path.read_text())
    del saved["history"]
    path.write_text(json.dumps(saved))
    ran: list[bool] = []
    monkeypatch.setattr(Project, "validate", lambda _project: ran.append(True) or [])

    assert hooks.cmd_stop(hooks.CLAUDE, stdin) == {}
    assert ran == [True]


def test_incremental_validation_reads_a_blob_record_like_full_validation(repo: Project) -> None:
    area = create(repo, "composer:area", "blobbed", {"title": "Blobbed"})
    baseline = set(repo.validate())
    token = repo.change_token()
    with sqlite3.connect(repo.store_path / "canon.db") as connection:
        connection.execute(
            "UPDATE records SET record_json = CAST(record_json AS BLOB) WHERE record_id = ?",
            (area["id"],),
        )

    delta = repo.validate_incremental(token)

    assert delta is not None
    reported = {error for bucket in delta.errors.values() for error in bucket}
    assert reported - baseline == _delta(repo, baseline)


def test_hook_stop_runs_a_full_validation_after_a_schema_sync(
    repo: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    stdin = claude_input(repo)
    hooks.cmd_start(hooks.CLAUDE, stdin)
    backend = open_backend(repo.store_path)
    schemas = repo.config()["schemas"]
    assert isinstance(schemas, dict)
    namespace = next(iter(schemas))
    text = backend.read_snapshot(namespace)
    assert text is not None
    backend.write_snapshot(namespace, text + "\n")
    ran: list[bool] = []
    monkeypatch.setattr(Project, "validate", lambda _project: ran.append(True) or [])

    assert hooks.cmd_stop(hooks.CLAUDE, stdin) == {}
    assert ran == [True]

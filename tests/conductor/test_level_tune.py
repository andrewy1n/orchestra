from __future__ import annotations

import json
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort

from orchestra import cli
from orchestra.canon.project import Project, open_store
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.composer import idea as ideas
from orchestra.composer.records import read_idea
from orchestra.score.planning.artifact_records import publish
from orchestra.tools import Git
from orchestra.tuner.evidence.levels import CheckResult, build_check_run_payload

IDEA_TYPE = "composer:idea"
SLOW = 400.0
FAST = 10.0

CONFIG = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[checks.slow]
kind = "static"
command = "true"

[checks.cheap]
kind = "static"
command = "true"

[checks.steady]
kind = "static"
command = "true"

[levels.nightly]
trigger = "commit"
budget = 60
checks = ["slow", "cheap", "steady"]
"""


@pytest.fixture(autouse=True)
def _unpinned_store(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CANON_STORE", "ORCHESTRA_STORE"):
        monkeypatch.delenv(name, raising=False)


class World:
    def __init__(self, repo: Path, store: Path, project: Project) -> None:
        self.repo = repo
        self.store = store
        self.project = project
        self._count = 0

    def run(
        self,
        check: str,
        result: CheckResult = "pass",
        duration: float = FAST,
        *,
        revision: str | None = None,
        flaky: bool = False,
        reused_from: str | None = None,
    ) -> Record:
        self._count += 1
        payload = build_check_run_payload(
            subject="nightly",
            check=check,
            kind="static",
            trigger="commit",
            levels=("nightly",),
            revision=revision if revision is not None else f"{self._count:040x}",
            attempts=2 if flaky else None,
            flaky=flaky,
            reused_from=reused_from,
            result=result,
            effort="",
            phase="nightly",
            duration_s=duration,
            skip_reason="unchanged" if result == "skip" else None,
        )
        return create(self.project, "tuner:check-run", "nightly", payload)

    def runs(
        self, check: str, count: int, result: CheckResult = "pass", duration: float = FAST
    ) -> None:
        for _ in range(count):
            self.run(check, result, duration)

    def escape(self, check: str) -> None:
        payload: JsonObject = {
            "check": check,
            "level": "merged",
            "revision": "f" * 40,
            "earlier_levels": ["nightly"],
        }
        create(self.project, "tuner:escape", "p1", payload)

    def tune(self, capsys: pytest.CaptureFixture[str]) -> JsonObject:
        argv = ["levels", "tune", "--cwd", str(self.repo), "--store", str(self.store)]
        assert cli.main(argv) == 0
        out: JsonObject = json.loads(capsys.readouterr().out)
        return out

    def ideas(self, check: str) -> list[Record]:
        return [
            idea
            for idea in open_store(self.store).list(IDEA_TYPE)
            if idea["payload"].get("source") == f"tune:{check}"
        ]


@pytest.fixture
def world(tmp_path: Path) -> World:
    repo = tmp_path / "repo"
    repo.mkdir()
    Git(repo).text("init", "-q", "-b", "main")
    (repo / "orchestra.toml").write_text(CONFIG, encoding="utf-8")
    store = tmp_path / "store"
    return World(repo, store, make_project(store))


def _only(world: World, check: str) -> Record:
    found = world.ideas(check)
    assert len(found) == 1, found
    return found[0]


def _live(world: World, check: str) -> list[Record]:
    return [idea for idea in world.ideas(check) if idea["lifecycle_state"] == "active"]


def _title(record: Record) -> str:
    body = record.get("body") or ""
    first = body.splitlines()[0] if body else record["subject"]
    return first[2:] if first.startswith("# ") else first


def test_propose_moving_a_slow_check_with_no_recent_failure_later(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.runs("slow", 20, duration=SLOW)
    world.tune(capsys)
    idea = _only(world, "slow")
    assert idea["payload"]["status"] == "open"
    assert "kind" not in idea["payload"]
    assert "phase" not in idea["payload"]
    assert idea["payload"]["labels"] == ["tooling"]
    body = idea.get("body") or ""
    assert body.startswith("# Tune check slow\n\n## Problem\n\n")
    for word in ("slow", "later", "400", "20"):
        assert word in body, body
    assert open_store(world.store).validate() == []


def test_propose_names_each_proposal_in_the_command_output(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.runs("slow", 20, duration=SLOW)
    out = world.tune(capsys)
    assert out["ok"] is True
    assert out["proposals"] == [
        {"check": "slow", "action": "later", "idea": _only(world, "slow")["id"]}
    ]


def test_propose_nothing_for_a_slow_check_that_failed_in_its_last_twenty_runs(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.runs("slow", 3, duration=SLOW)
    world.run("slow", "fail", SLOW)
    world.runs("slow", 19, duration=SLOW)
    world.tune(capsys)
    assert world.ideas("slow") == []


def test_propose_later_when_the_failure_is_older_than_twenty_runs(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.run("slow", "fail", SLOW)
    world.runs("slow", 20, duration=SLOW)
    world.tune(capsys)
    assert len(world.ideas("slow")) == 1


def test_propose_nothing_for_a_slow_check_with_too_little_data(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.runs("slow", 19, duration=SLOW)
    out = world.tune(capsys)
    assert out["proposals"] == []
    assert world.ideas("slow") == []


def test_propose_nothing_for_a_check_that_is_not_slow(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.runs("steady", 30, duration=300.0)
    world.tune(capsys)
    assert world.ideas("steady") == []


def test_propose_moving_a_cheap_check_in_an_escape_earlier(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.runs("cheap", 5, duration=FAST)
    world.escape("cheap")
    world.tune(capsys)
    body = _only(world, "cheap").get("body") or ""
    for word in ("cheap", "earlier", "escape"):
        assert word in body, body


def test_propose_nothing_for_a_cheap_check_in_no_escape(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.runs("cheap", 10, duration=FAST)
    world.escape("steady")
    world.tune(capsys)
    assert world.ideas("cheap") == []


def test_propose_nothing_for_a_slow_check_in_an_escape(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.runs("slow", 10, duration=SLOW)
    world.escape("slow")
    world.tune(capsys)
    assert world.ideas("slow") == []


def test_propose_nothing_for_fifty_runs_with_no_failure(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.runs("steady", 50)
    assert world.tune(capsys)["proposals"] == []
    assert world.ideas("steady") == []


def _flaky(world: World, check: str, duration: float = FAST) -> None:
    revision = "a" * 40
    world.run(check, "fail", duration, revision=revision)
    world.run(check, "pass", duration, revision=revision)
    world.run(check, "pass", duration, flaky=True)


def test_propose_fix_flake_before_moving_checks(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _flaky(world, "cheap")
    world.runs("cheap", 3)
    world.escape("cheap")
    _flaky(world, "slow", SLOW)
    world.runs("slow", 46, duration=SLOW)
    original = world.run("slow", duration=SLOW)
    world.run("slow", duration=SLOW, reused_from=original["id"])
    world.runs("slow", 5, result="skip")

    assert world.tune(capsys)["proposals"] == [
        {"check": check, "action": "fix-flake", "idea": _only(world, check)["id"]}
        for check in ("cheap", "slow")
    ]
    assert "2 flaky revisions in 6 runs" in (_only(world, "cheap").get("body") or "")
    assert "2 flaky revisions in 50 runs" in (_only(world, "slow").get("body") or "")


def test_propose_nothing_for_flake_at_one_revision(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    revision = "a" * 40
    world.run("steady", "fail", revision=revision)
    world.run("steady", revision=revision, flaky=True)
    assert world.tune(capsys)["proposals"] == []


def test_propose_nothing_for_flake_outside_the_last_fifty_counted_runs(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _flaky(world, "steady")
    world.runs("steady", 48)
    assert world.tune(capsys)["proposals"] == []


def test_propose_nothing_for_a_check_missing_from_the_catalog(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _flaky(world, "retired")
    world.tune(capsys)
    assert world.ideas("retired") == []


def test_propose_keeps_one_open_idea_per_check_and_a_rerun_updates_it(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _flaky(world, "steady")
    world.tune(capsys)
    first = _only(world, "steady")
    world.tune(capsys)
    assert _only(world, "steady") == first
    world.runs("steady", 5)
    world.tune(capsys)
    again = _only(world, "steady")
    assert again["id"] == first["id"]
    assert "2 flaky revisions in 8 runs" in (again.get("body") or "")


def test_propose_writes_no_record_on_a_rerun_with_the_same_evidence(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _flaky(world, "steady")
    world.tune(capsys)
    idea = _only(world, "steady")["id"]
    written = len(open_store(world.store).history(idea))
    out = world.tune(capsys)
    assert out["proposals"] == [{"check": "steady", "action": "fix-flake", "idea": idea}]
    assert len(open_store(world.store).history(idea)) == written


def test_propose_opens_a_new_idea_after_the_old_one_was_dismissed(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _flaky(world, "steady")
    world.tune(capsys)
    first = _only(world, "steady")
    ideas.dismiss(open_store(world.store), first["subject"], "wont-do")
    world.tune(capsys)
    live = _live(world, "steady")
    assert len(live) == 2
    assert len({idea["subject"] for idea in live}) == 2
    assert [idea["payload"]["status"] for idea in live].count("open") == 1
    opened = next(idea for idea in live if idea["payload"]["status"] == "open")
    dismissed = next(idea for idea in live if idea["payload"]["status"] == "dismissed")
    assert opened["id"] != first["id"]
    assert dismissed["subject"] == first["subject"]
    predecessor = open_store(world.store).get(first["id"])
    assert predecessor["lifecycle_state"] == "superseded"
    assert predecessor["payload"]["status"] == "open"


def test_propose_opens_a_new_idea_after_the_old_one_was_answered(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _flaky(world, "steady")
    world.tune(capsys)
    first = _only(world, "steady")
    store = open_store(world.store)
    pin = publish(store, "research", world.repo / "research.md", b"# Findings\n")["id"]
    current = read_idea(first)
    ideas.edit_idea(
        store,
        first["subject"],
        title=_title(first),
        area="",
        problem=current.problem,
        success=current.success or None,
        question="Why does the check flake?",
        expected_revision=first["revision"],
    )
    ideas.research(open_store(world.store), first["subject"], [pin])
    ideas.answer(open_store(world.store), first["subject"], "The fixture is racy.")
    world.tune(capsys)
    live = _live(world, "steady")
    assert [idea["payload"]["status"] for idea in live].count("open") == 1
    answered = next(idea for idea in live if idea["payload"].get("dismissed_reason") == "answered")
    opened = next(idea for idea in live if idea["payload"]["status"] == "open")
    assert answered["subject"] == first["subject"]
    assert opened["subject"] != first["subject"]


def test_propose_opens_a_new_idea_after_the_old_one_was_promoted(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _flaky(world, "steady")
    world.tune(capsys)
    first = _only(world, "steady")
    store = open_store(world.store)
    seed_effort(store)
    current = read_idea(first)
    ideas.edit_idea(
        store,
        first["subject"],
        title=_title(first),
        area="",
        problem=current.problem,
        success="The check is stable.",
        question=None,
        expected_revision=first["revision"],
    )
    ideas.promote(open_store(world.store), first["subject"], phase="p1")
    world.tune(capsys)
    live = _live(world, "steady")
    assert [idea["payload"]["status"] for idea in live].count("open") == 1
    promoted = next(idea for idea in live if idea["payload"]["status"] == "promoted")
    opened = next(idea for idea in live if idea["payload"]["status"] == "open")
    assert promoted["subject"] == first["subject"]
    assert opened["subject"] != first["subject"]


def test_a_repeat_run_updates_the_live_idea_after_research(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _flaky(world, "steady")
    world.tune(capsys)
    first = _only(world, "steady")
    store = open_store(world.store)
    pin = publish(store, "research", world.repo / "research.md", b"# Findings\n")["id"]
    ideas.research(store, first["subject"], [pin])
    live_before = next(idea for idea in _live(world, "steady"))
    world.run("steady", "fail", revision="c" * 40)
    world.run("steady", revision="c" * 40)
    world.tune(capsys)
    live = _live(world, "steady")
    assert len(live) == 1
    again = live[0]
    assert again["id"] == live_before["id"]
    assert again["payload"]["artifact_pins"] == [pin]
    assert again["payload"]["status"] == "open"
    assert "3 flaky revisions" in (again.get("body") or "")
    predecessor = open_store(world.store).get(first["id"])
    assert predecessor["lifecycle_state"] == "superseded"
    assert "3 flaky revisions" not in (predecessor.get("body") or "")


def proposals(out: JsonObject) -> list[JsonValue]:
    found = out["proposals"]
    assert isinstance(found, list)
    return found


def _bytes(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and ".git" not in path.relative_to(root).parts
    }


def test_catalog_files_are_byte_identical_after_a_tune(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _flaky(world, "steady")
    world.runs("slow", 20, duration=SLOW)
    (world.repo / "extra.toml").write_text("[x]\n", encoding="utf-8")
    before = _bytes(world.repo)
    out = world.tune(capsys)
    assert len(proposals(out)) == 2
    assert _bytes(world.repo) == before
    world.tune(capsys)
    assert _bytes(world.repo) == before


def test_catalog_is_read_even_when_orchestra_toml_is_read_only(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _flaky(world, "steady")
    config = world.repo / "orchestra.toml"
    config.chmod(0o444)
    world.tune(capsys)
    assert config.read_text(encoding="utf-8") == CONFIG


def test_a_repeat_run_changes_only_the_problem_and_keeps_the_other_sections_and_pins(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.runs("slow", 20, duration=SLOW)
    world.tune(capsys)
    first = _only(world, "slow")
    store = open_store(world.store)
    pin = publish(store, "research", world.repo / "research.md", b"# Findings\n")["id"]
    body = (first.get("body") or "").rstrip() + "\n\n## Success\n\nThe check is quick.\n"
    store.supersede(first["id"], payload={"artifact_pins": [pin]}, body=body)
    world.runs("slow", 1, duration=SLOW)
    world.tune(capsys)
    (again,) = [idea for idea in world.ideas("slow") if idea["lifecycle_state"] == "active"]
    text = again.get("body") or ""
    assert text.startswith("# Tune check slow\n\n## Problem\n\n")
    assert "## Success\n\nThe check is quick." in text
    assert again["payload"]["artifact_pins"] == [pin]
    assert "kind" not in again["payload"]
    assert text.count("## Problem") == 1
    assert open_store(world.store).validate() == []


def test_a_repeat_run_with_the_same_proposal_writes_nothing(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.runs("slow", 20, duration=SLOW)
    world.tune(capsys)
    token = open_store(world.store).change_token()
    world.tune(capsys)
    assert open_store(world.store).change_token() == token


def test_a_legacy_proposal_section_becomes_the_problem(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.runs("slow", 20, duration=SLOW)
    world.tune(capsys)
    store = open_store(world.store)
    first = _only(world, "slow")
    store.update(first["id"], body="# Tune check slow\n\n## Proposal\n\nOld text.")
    world.tune(capsys)
    text = _only(world, "slow").get("body") or ""
    assert "## Proposal" not in text
    assert "Old text." not in text
    assert "## Problem" in text

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra import cli
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.config.project_config import load_project_config
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE
from orchestra.tuner.evidence.level_stats import check_stats
from orchestra.tuner.evidence.levels import CheckResult, build_check_run_payload

EFFORT = "eff"
UNKNOWN_REVISION = "0123456789012345678901234567890123456789"

CONFIG = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[checks.lint]
kind = "static"
command = "true"
scope = ["src/**"]

[checks.whole]
kind = "static"
command = "true"

[checks.hint]
kind = "static"
command = "true"
gate = "advise"
scope = ["src/**"]

[levels.land]
trigger = "land"
budget = 60
checks = ["lint", "whole", "hint"]
"""


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)
    return done.stdout.strip()


@dataclass
class World:
    repo: Path
    store: Path
    project: Project

    def commit(self, path: str, text: str) -> str:
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", f"change {path}")
        return _git(self.repo, "rev-parse", "HEAD")

    def head(self) -> str:
        return _git(self.repo, "rev-parse", "HEAD")

    def record(
        self,
        result: CheckResult,
        revision: str,
        *,
        check: str = "lint",
        subject: str = "ph",
        duration_s: float | None = None,
        timed_out: bool = False,
        reused_from: str | None = None,
        attempts: int | None = None,
        flaky: bool = False,
    ) -> Record:
        payload = build_check_run_payload(
            subject=subject,
            check=check,
            kind="static",
            trigger="land",
            levels=("land",),
            revision=revision,
            result=result,
            effort=EFFORT,
            phase=subject,
            duration_s=duration_s,
            timed_out=timed_out,
            reused_from=reused_from,
            skip_reason="no changed path in scope" if result == "skip" else None,
            attempts=attempts,
            flaky=flaky,
        )
        return self.project.create(record_type=CHECK_RUN_TYPE, subject=subject, payload=payload)

    def argv(self) -> list[str]:
        return ["levels", "stats", "--cwd", str(self.repo), "--store", str(self.store)]

    def stats(self, capsys: pytest.CaptureFixture[str]) -> dict[str, dict[str, object]]:
        code = cli.main(self.argv())
        out, err = capsys.readouterr()
        assert code == 0, err
        return json.loads(out)["checks"]

    def check(self, capsys: pytest.CaptureFixture[str], name: str = "lint") -> dict[str, object]:
        checks = self.stats(capsys)
        assert name in checks
        return checks[name]


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    store = tmp_path / "store"
    project = make_project(store)
    create(project, "score:effort", EFFORT, {"goal": "g", "kind": "deliver"})
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    made = World(repo, store, project)
    made.commit("orchestra.toml", CONFIG)
    return made


def _catch(entry: dict[str, object]) -> tuple[object, object, object, object]:
    return (
        entry["blocking_failures"],
        entry["caught"],
        entry["unresolved"],
        entry["catch_rate"],
    )


def test_rates_runtime_excludes_skip_and_reused_records(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    head = world.head()
    original = world.record("pass", head, duration_s=1.0)
    world.record("pass", head, duration_s=2.0)
    world.record("pass", head, duration_s=9.0)
    world.record("pass", head, duration_s=500.0, reused_from=original["id"])
    world.record("skip", head, duration_s=700.0)
    entry = world.check(capsys)
    assert (entry["runs"], entry["median_s"], entry["total_s"]) == (3, 2.0, 12.0)


def test_rates_fail_rate_counts_failures_and_timeouts(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    first = world.head()
    original = world.record("pass", first)
    world.record("fail", world.commit("src/a.txt", "1"))
    world.record("pass", world.commit("src/a.txt", "2"), timed_out=True)
    world.record("pass", world.commit("src/a.txt", "3"))
    world.record("pass", world.commit("src/a.txt", "4"), reused_from=original["id"])
    world.record("skip", world.commit("src/a.txt", "5"))
    entry = world.check(capsys)
    assert (entry["runs"], entry["fail_rate"], entry["flake_rate"]) == (4, 0.5, 0.0)


def test_rates_flake_rate_counts_a_pass_after_retry(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.record("pass", world.head(), attempts=2, flaky=True)
    world.record("pass", world.commit("src/a.txt", "1"), attempts=1)
    world.record("pass", world.commit("src/a.txt", "2"))
    world.record("pass", world.commit("src/a.txt", "3"))
    assert world.check(capsys)["flake_rate"] == 0.25


def test_rates_flake_rate_counts_pass_and_fail_at_one_revision(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    mixed = world.head()
    world.record("fail", mixed)
    world.record("pass", mixed, subject="other")
    world.record("pass", world.commit("src/a.txt", "1"))
    world.record("fail", world.commit("src/a.txt", "2"))
    world.record("fail", world.head())
    assert world.check(capsys)["flake_rate"] == 0.4


def test_rates_flake_rate_does_not_mix_checks(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    head = world.head()
    world.record("fail", head, check="lint")
    world.record("pass", head, check="whole")
    checks = world.stats(capsys)
    assert sorted(checks) == ["lint", "whole"]
    assert (checks["lint"]["fail_rate"], checks["lint"]["flake_rate"]) == (1.0, 0.0)
    assert (checks["whole"]["fail_rate"], checks["whole"]["flake_rate"]) == (0.0, 0.0)


def test_rates_are_null_without_a_counted_run(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.record("skip", world.head())
    assert world.check(capsys) == {
        "runs": 0,
        "median_s": None,
        "total_s": None,
        "fail_rate": None,
        "flake_rate": None,
        "catch_rate": None,
        "blocking_failures": 0,
        "caught": 0,
        "unresolved": 0,
    }


def test_rates_ignore_records_without_a_check(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.project.create(
        record_type=CHECK_RUN_TYPE,
        subject="ph",
        payload={
            "phase": "p",
            "criterion_id": "ph-manual",
            "revision": world.head(),
            "result": "fail",
            "effort": EFFORT,
            "method": "manual",
            "signed_by": "someone",
        },
    )
    world.record("pass", world.head())
    assert list(world.stats(capsys)) == ["lint"]


def test_rates_cover_a_check_that_left_the_catalog(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    broken = world.head()
    world.record("fail", broken, check="retired")
    world.record("pass", world.commit("src/a.txt", "1"), check="retired")
    entry = world.check(capsys, "retired")
    assert (entry["runs"], entry["fail_rate"]) == (2, 0.5)
    assert (entry["blocking_failures"], entry["catch_rate"]) == (0, None)


def test_rates_are_available_as_a_plain_function(world: World) -> None:
    world.record("fail", world.head(), duration_s=4.0)
    found = check_stats(world.project.records(), load_project_config(world.repo), world.repo)
    assert "lint" in found
    assert (found["lint"].runs, found["lint"].fail_rate, found["lint"].total_s) == (1, 1.0, 4.0)


def test_rates_command_writes_no_records(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.record("pass", world.head())
    before = [(r["id"], r["revision"]) for r in world.project.records()]
    world.check(capsys)
    assert [(r["id"], r["revision"]) for r in world.project.records()] == before


def test_rates_command_exits_non_zero_on_a_store_read_error(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.record("pass", world.head())
    databases = list(world.store.rglob("*.db"))
    assert databases
    for database in databases:
        for companion in database.parent.glob(f"{database.name}-*"):
            companion.unlink()
        database.write_bytes(b"not a database" * 512)
    code = cli.main(world.argv())
    out, err = capsys.readouterr()
    assert code != 0, out
    assert "store" in err


def test_catch_counts_a_failure_fixed_in_scope_before_the_next_pass(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.record("fail", world.head())
    world.commit("src/a.txt", "fix")
    world.record("pass", world.commit("docs/d.txt", "note"))
    assert _catch(world.check(capsys)) == (1, 1, 0, 1.0)


def test_catch_needs_a_commit_that_touches_the_check_scope(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.record("fail", world.head())
    world.record("pass", world.commit("docs/d.txt", "note"))
    assert _catch(world.check(capsys)) == (1, 0, 0, 0.0)


def test_catch_counts_any_commit_for_a_check_without_scope(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.record("fail", world.head(), check="whole")
    world.record("pass", world.commit("docs/d.txt", "note"), check="whole")
    assert _catch(world.check(capsys, "whole")) == (1, 1, 0, 1.0)


def test_catch_counts_a_scope_commit_that_a_later_commit_reverts(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.commit("src/a.txt", "base")
    world.record("fail", world.head())
    world.commit("src/a.txt", "try")
    world.record("pass", world.commit("src/a.txt", "base"))
    assert _catch(world.check(capsys)) == (1, 1, 0, 1.0)


def test_catch_counts_a_fix_that_arrives_through_a_merge(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _git(world.repo, "branch", "side")
    world.record("fail", world.commit("docs/d.txt", "broken"))
    _git(world.repo, "switch", "-q", "side")
    world.commit("src/a.txt", "fix")
    _git(world.repo, "switch", "-q", "main")
    _git(world.repo, "merge", "-q", "--no-ff", "--no-edit", "side")
    world.record("pass", world.head())
    assert _catch(world.check(capsys)) == (1, 1, 0, 1.0)


def test_catch_ignores_a_pass_that_does_not_descend_from_the_failure(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    _git(world.repo, "branch", "side")
    world.record("fail", world.commit("docs/d.txt", "broken"))
    _git(world.repo, "switch", "-q", "side")
    world.record("pass", world.commit("src/a.txt", "elsewhere"))
    assert _catch(world.check(capsys)) == (1, 0, 0, 0.0)


def test_catch_needs_a_later_pass(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.record("pass", world.head())
    world.record("fail", world.commit("src/a.txt", "1"))
    world.commit("src/a.txt", "2")
    assert _catch(world.check(capsys)) == (1, 0, 0, 0.0)


def test_catch_rejects_a_pass_at_the_failing_revision(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    broken = world.head()
    world.record("fail", broken)
    world.record("pass", broken)
    world.record("pass", world.commit("src/a.txt", "later"))
    assert _catch(world.check(capsys)) == (1, 0, 0, 0.0)


def test_catch_is_decided_by_the_next_pass_only(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.record("fail", world.head())
    world.record("pass", world.commit("docs/d.txt", "note"))
    world.record("pass", world.commit("src/a.txt", "later"))
    assert _catch(world.check(capsys)) == (1, 0, 0, 0.0)


def test_catch_counts_each_failure_before_the_next_pass(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.record("fail", world.head())
    world.record("fail", world.commit("src/a.txt", "half"))
    fixed = world.commit("docs/d.txt", "note")
    world.record("pass", fixed)
    assert _catch(world.check(capsys)) == (2, 1, 0, 0.5)


def test_catch_does_not_end_the_window_at_a_skip_or_reused_record(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    original = world.record("pass", world.head())
    world.record("fail", world.head())
    note = world.commit("docs/d.txt", "note")
    world.record("skip", note)
    world.record("pass", note, reused_from=original["id"])
    world.record("pass", world.commit("src/a.txt", "fix"))
    assert _catch(world.check(capsys)) == (1, 1, 0, 1.0)


def test_catch_matches_passes_by_subject(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.record("fail", world.head(), subject="one")
    world.record("pass", world.commit("src/a.txt", "fix"), subject="two")
    assert _catch(world.check(capsys)) == (1, 0, 0, 0.0)


def test_catch_follows_write_order(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    broken = world.head()
    world.record("pass", world.commit("src/a.txt", "fix"))
    world.record("fail", broken)
    assert _catch(world.check(capsys)) == (1, 0, 0, 0.0)


def test_catch_reports_revisions_that_git_cannot_resolve(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    broken = world.head()
    fixed = world.commit("src/a.txt", "fix")
    world.record("fail", UNKNOWN_REVISION, subject="one")
    world.record("pass", fixed, subject="one")
    world.record("fail", broken, subject="two")
    world.record("pass", UNKNOWN_REVISION, subject="two")
    world.record("fail", broken, subject="three")
    world.record("pass", fixed, subject="three")
    entry = world.check(capsys)
    assert (entry["blocking_failures"], entry["caught"], entry["unresolved"]) == (3, 1, 2)
    assert entry["catch_rate"] == pytest.approx(1 / 3)


def test_catch_ignores_advisory_failures(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.record("fail", world.head(), check="hint")
    world.record("pass", world.commit("src/a.txt", "fix"), check="hint")
    assert _catch(world.check(capsys, "hint")) == (0, 0, 0, None)

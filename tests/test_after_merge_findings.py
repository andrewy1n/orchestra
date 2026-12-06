from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from quarantine_support import temporary_key

from orchestra import cli
from orchestra.canon.project import open_store
from orchestra.canon.types import JsonObject, Record
from orchestra.stage.handoff import hook_handoff_sections
from orchestra.tools import Git
from orchestra.tuner.evidence.bundle import sign_bundle, write_bundle
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE, FINDING_TYPE
from orchestra.views.read.snapshot import load_snapshot, load_work_snapshot, with_landing

MERGED_AREA = "delivery"
NIGHTLY_AREA = "reliability"
PHASE_AREA_LEVEL = "merged"
SCHEDULE_LEVEL = "nightly"
PULL_NUMBER = 7

CONFIG = f"""\
[verify.unit]
runner = ["python3", "-m", "pytest", "{{tests}}", "--junitxml={{report}}"]

[land]
adapter = "github-pr"

[checks.good]
kind = "static"
command = "true"

[checks.smoke]
kind = "static"
command = "false"

[checks.audit]
kind = "static"
command = "false"

[checks.hint]
kind = "static"
command = "false"
gate = "advise"

[levels.{PHASE_AREA_LEVEL}]
trigger = "post-merge"
area = "{MERGED_AREA}"
budget = 60
checks = ["good", "smoke", "hint"]

[levels.double]
trigger = "post-merge"
area = "{MERGED_AREA}"
budget = 60
checks = ["smoke", "audit"]

[levels.{SCHEDULE_LEVEL}]
trigger = "schedule"
area = "{NIGHTLY_AREA}"
budget = 60
checks = ["good", "smoke", "hint"]

[levels.gated]
trigger = "phase-verify"
budget = 60
checks = ["smoke"]
"""

FAKE_GH = """\
#!/bin/sh
if [ "$1" = "--version" ]; then echo "gh version 2.60.0"; exit 0; fi
if [ -f "$FAKE_GH_DIR/down" ]; then echo "gh: service unavailable" >&2; exit 1; fi
for arg in "$@"; do
  case "$arg" in
    *commits/*/pulls*)
      sha=${arg#*commits/}
      sha=${sha%%/pulls*}
      if [ -f "$FAKE_GH_DIR/$sha" ]; then cat "$FAKE_GH_DIR/$sha"; else echo "[]"; fi
      exit 0
      ;;
  esac
done
echo "unexpected gh $*" >&2
exit 1
"""


@pytest.fixture(autouse=True)
def _unpinned_store(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CANON_STORE", "ORCHESTRA_STORE"):
        monkeypatch.delenv(name, raising=False)


def _git(root: Path, *args: str) -> str:
    return Git(root).text("-c", "user.name=t", "-c", "user.email=t@t", *args)


def _commit_file(root: Path, name: str) -> str:
    (root / name).write_text(f"{name}\n", encoding="utf-8")
    _git(root, "add", name)
    _git(root, "commit", "-qm", name)
    return _git(root, "rev-parse", "HEAD")


def _phase_head(root: Path, phase: str) -> str:
    _git(root, "checkout", "-q", "-b", f"phase/{phase}", "main")
    head = _commit_file(root, f"{phase}.txt")
    _git(root, "checkout", "-q", "main")
    return head


def _squash(root: Path, head: str) -> str:
    tree = _git(root, "rev-parse", f"{head}^{{tree}}")
    commit = _git(root, "commit-tree", tree, "-p", "main", "-m", "squash")
    _git(root, "merge", "-q", "--ff-only", commit)
    return commit


@dataclass
class World:
    repo: Path
    store: Path
    bundle: Path
    key: Path
    github: Path
    capsys: pytest.CaptureFixture[str]

    def area(self, subject: str) -> None:
        create(
            open_store(self.store),
            "composer:area",
            subject,
            {"title": subject},
            "## Scope\n\nText.",
        )

    def landing(self, phase: str, effort: str, head: str, number: int = PULL_NUMBER) -> None:
        create(
            open_store(self.store),
            "conductor:landing",
            phase,
            {
                "phase": phase,
                "effort": effort,
                "number": number,
                "url": f"https://github.com/o/r/pull/{number}",
                "head_sha": head,
                "result": "success",
            },
        )

    def landed_head(self) -> str:
        head = _phase_head(self.repo, "p1")
        _git(self.repo, "merge", "-q", "--ff-only", head)
        self.landing("p1", "alpha", head)
        return head

    def pulls(self, commit: str, *numbers: int) -> None:
        listed = json.dumps([{"number": number} for number in numbers])
        (self.github / commit).write_text(listed, encoding="utf-8")

    def produce(self, level: str) -> list[JsonObject]:
        argv = ["levels", "run", "--cwd", str(self.repo), "--level", level]
        cli.main([*argv, "--bundle", str(self.bundle), "--key", str(self.key)])
        self.capsys.readouterr()
        results: list[JsonObject] = json.loads(self.bundle.read_text(encoding="utf-8"))
        return results

    def ingest(self) -> tuple[int, str]:
        argv = ["verify", "ingest", "--bundle", str(self.bundle)]
        code = cli.main([*argv, "--cwd", str(self.repo), "--store", str(self.store)])
        return code, self.capsys.readouterr().err

    def ingested(self) -> None:
        code, err = self.ingest()
        assert code == 0, err

    def records(self, record_type: str) -> list[Record]:
        return open_store(self.store).list(record_type)

    def findings(self) -> list[Record]:
        return self.records(FINDING_TYPE)

    def only_finding(self) -> Record:
        found = self.findings()
        assert len(found) == 1, found
        return found[0]

    def assert_on_phase(self, phase: str, effort: str) -> None:
        finding = self.only_finding()
        assert finding["subject"] == phase
        assert finding["payload"]["effort"] == effort
        assert finding["payload"]["phase"] == phase
        assert open_store(self.store).validate() == []

    def assert_on_area(self, area: str) -> None:
        finding = self.only_finding()
        assert finding["subject"] == area
        assert finding["payload"]["area"] == area
        assert finding["payload"].get("effort", "") == ""
        assert finding["payload"].get("phase", "") == ""
        assert open_store(self.store).validate() == []


def _describes(finding: Record, *words: str) -> None:
    text = json.dumps([finding["payload"], finding.get("body")])
    for word in words:
        assert word in text


@pytest.fixture
def world(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> World:
    key = temporary_key(tmp_path / "keys")
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "orchestra.toml").write_text(CONFIG, encoding="utf-8")
    kind, blob = key.with_suffix(".pub").read_text(encoding="utf-8").split()[:2]
    signers = repo / ".tuner" / "allowed_signers"
    signers.parent.mkdir()
    signers.write_text(f'ci namespaces="tuner-check" {kind} {blob}\n', encoding="utf-8")
    _git(repo, "add", "-f", "orchestra.toml", ".tuner/allowed_signers")
    _git(repo, "commit", "-qm", "base")
    github = tmp_path / "github"
    github.mkdir()
    shim = tmp_path / "bin" / "gh"
    shim.parent.mkdir()
    shim.write_text(FAKE_GH, encoding="utf-8")
    shim.chmod(shim.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{shim.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_DIR", str(github))
    store = tmp_path / "store"
    project = make_project(store)
    seed_effort(project, "alpha", "p1")
    seed_effort(project, "beta", "p2")
    return World(repo, store, tmp_path / "bundle.json", key, github, capsys)


@pytest.fixture
def areas(world: World) -> None:
    world.area(MERGED_AREA)
    world.area(NIGHTLY_AREA)


@pytest.mark.usefixtures("areas")
def test_post_merge_failure_at_the_landed_head_writes_a_finding_on_that_phase(
    world: World,
) -> None:
    head = world.landed_head()
    world.produce(PHASE_AREA_LEVEL)
    world.ingested()
    world.assert_on_phase("p1", "alpha")
    finding = world.only_finding()
    assert finding["payload"]["needs"] != "none"
    _describes(finding, "smoke", head)


@pytest.mark.usefixtures("areas")
def test_post_merge_failure_at_a_merge_commit_is_attributed_by_its_parent(world: World) -> None:
    head = _phase_head(world.repo, "p1")
    _commit_file(world.repo, "other.txt")
    _git(world.repo, "merge", "-q", "--no-ff", "-m", "merge", head)
    world.landing("p1", "alpha", head)
    world.produce(PHASE_AREA_LEVEL)
    world.ingested()
    world.assert_on_phase("p1", "alpha")


@pytest.mark.usefixtures("areas")
def test_post_merge_failure_at_a_squash_commit_is_attributed_by_its_tree(world: World) -> None:
    head = _phase_head(world.repo, "p1")
    _squash(world.repo, head)
    world.landing("p1", "alpha", head)
    world.produce(PHASE_AREA_LEVEL)
    world.ingested()
    world.assert_on_phase("p1", "alpha")


@pytest.mark.usefixtures("areas")
def test_post_merge_failure_is_attributed_by_the_pull_request_github_reports(
    world: World,
) -> None:
    head = _phase_head(world.repo, "p1")
    _commit_file(world.repo, "other.txt")
    _git(world.repo, "merge", "-q", "--squash", head)
    _git(world.repo, "commit", "-qm", "squash")
    world.landing("p1", "alpha", head)
    world.landing("p2", "beta", "b" * 40, number=8)
    world.pulls(_git(world.repo, "rev-parse", "HEAD"), PULL_NUMBER)
    world.produce(PHASE_AREA_LEVEL)
    world.ingested()
    world.assert_on_phase("p1", "alpha")


@pytest.mark.usefixtures("areas")
def test_post_merge_failure_without_a_matching_landing_goes_to_the_level_area(
    world: World,
) -> None:
    world.landing("p1", "alpha", _phase_head(world.repo, "p1"))
    commit = _commit_file(world.repo, "other.txt")
    world.pulls(commit, 99)
    world.produce(PHASE_AREA_LEVEL)
    world.ingested()
    world.assert_on_area(MERGED_AREA)


@pytest.mark.usefixtures("areas")
def test_post_merge_failure_matching_two_phases_goes_to_the_level_area(world: World) -> None:
    head = world.landed_head()
    world.landing("p2", "beta", head, number=8)
    world.produce(PHASE_AREA_LEVEL)
    world.ingested()
    world.assert_on_area(MERGED_AREA)


@pytest.mark.usefixtures("areas")
def test_post_merge_gate_is_read_at_the_result_revision(world: World) -> None:
    world.landed_head()
    world.produce(PHASE_AREA_LEVEL)
    relaxed = CONFIG.replace('command = "false"', 'command = "false"\ngate = "advise"', 2)
    (world.repo / "orchestra.toml").write_text(relaxed, encoding="utf-8")
    _git(world.repo, "commit", "-qam", "relax")
    world.ingested()
    _describes(world.only_finding(), "smoke")


@pytest.mark.usefixtures("areas")
def test_post_merge_check_unknown_at_the_revision_counts_as_blocking(world: World) -> None:
    results = world.produce(PHASE_AREA_LEVEL)
    renamed = CONFIG.replace("[checks.hint]", "[checks.renamed]").replace('"hint"', '"renamed"')
    (world.repo / "orchestra.toml").write_text(renamed, encoding="utf-8")
    _git(world.repo, "commit", "-qam", "rename")
    hint = next(result for result in results if result["check"] == "hint")
    body = {name: value for name, value in hint.items() if name != "signature"}
    body["revision"] = _git(world.repo, "rev-parse", "HEAD")
    write_bundle(world.bundle, sign_bundle([body], world.key))
    world.ingested()
    _describes(world.only_finding(), "hint")


@pytest.mark.usefixtures("areas")
def test_post_merge_writes_one_finding_per_blocking_failure(world: World) -> None:
    world.landed_head()
    world.produce("double")
    world.ingested()
    found = world.findings()
    assert len(found) == 2
    assert [finding["subject"] for finding in found] == ["p1", "p1"]
    text = [json.dumps([finding["payload"], finding.get("body")]) for finding in found]
    assert sum("smoke" in entry for entry in text) == 1
    assert sum("audit" in entry for entry in text) == 1


@pytest.mark.usefixtures("areas")
def test_post_merge_repeat_ingest_writes_no_second_finding(world: World) -> None:
    world.landed_head()
    world.produce(PHASE_AREA_LEVEL)
    world.ingested()
    first = world.only_finding()
    world.ingested()
    assert world.only_finding()["id"] == first["id"]


def test_post_merge_attributed_failure_needs_no_area_record(world: World) -> None:
    world.landed_head()
    world.produce(PHASE_AREA_LEVEL)
    world.ingested()
    world.assert_on_phase("p1", "alpha")


def test_post_merge_missing_area_record_is_reported_and_a_repeat_ingest_repairs(
    world: World,
) -> None:
    results = world.produce(PHASE_AREA_LEVEL)
    code, err = world.ingest()
    assert code != 0
    assert MERGED_AREA in err
    assert len(world.records(CHECK_RUN_TYPE)) == len(results)
    assert world.findings() == []
    world.area(MERGED_AREA)
    world.ingested()
    world.assert_on_area(MERGED_AREA)
    assert len(world.records(CHECK_RUN_TYPE)) == len(results)


@pytest.mark.usefixtures("areas")
def test_post_merge_github_failure_is_reported_and_a_repeat_ingest_repairs(
    world: World,
) -> None:
    head = _phase_head(world.repo, "p1")
    _commit_file(world.repo, "other.txt")
    world.landing("p1", "alpha", head)
    down = world.github / "down"
    down.touch()
    world.produce(PHASE_AREA_LEVEL)
    code, err = world.ingest()
    assert code != 0
    assert "service unavailable" in err
    assert world.findings() == []
    down.unlink()
    world.ingested()
    world.assert_on_area(MERGED_AREA)


@pytest.mark.usefixtures("areas")
def test_post_merge_revision_that_is_not_a_commit_is_reported(world: World) -> None:
    world.landed_head()
    results = world.produce(PHASE_AREA_LEVEL)
    smoke = next(result for result in results if result["check"] == "smoke")
    body = {name: value for name, value in smoke.items() if name != "signature"}
    tree = _git(world.repo, "rev-parse", "HEAD^{tree}")
    body["revision"] = tree
    write_bundle(world.bundle, sign_bundle([body], world.key))
    code, err = world.ingest()
    assert code != 0
    assert tree in err
    assert world.findings() == []


@pytest.mark.usefixtures("areas")
def test_schedule_failure_writes_a_finding_on_the_level_area(world: World) -> None:
    world.produce(SCHEDULE_LEVEL)
    world.ingested()
    world.assert_on_area(NIGHTLY_AREA)
    finding = world.only_finding()
    assert finding["payload"]["needs"] != "none"
    _describes(finding, "smoke", _git(world.repo, "rev-parse", "HEAD"))


@pytest.mark.usefixtures("areas")
def test_schedule_failure_at_a_landed_commit_still_goes_to_the_level_area(world: World) -> None:
    world.landed_head()
    world.produce(SCHEDULE_LEVEL)
    world.ingested()
    world.assert_on_area(NIGHTLY_AREA)


@pytest.mark.usefixtures("areas")
def test_schedule_repeat_ingest_writes_no_second_finding(world: World) -> None:
    world.produce(SCHEDULE_LEVEL)
    world.ingested()
    first = world.only_finding()
    world.ingested()
    assert world.only_finding()["id"] == first["id"]


def test_schedule_missing_area_record_is_reported_and_a_repeat_ingest_repairs(
    world: World,
) -> None:
    results = world.produce(SCHEDULE_LEVEL)
    code, err = world.ingest()
    assert code != 0
    assert NIGHTLY_AREA in err
    assert len(world.records(CHECK_RUN_TYPE)) == len(results)
    assert world.findings() == []
    world.area(NIGHTLY_AREA)
    world.ingested()
    world.assert_on_area(NIGHTLY_AREA)


@pytest.mark.usefixtures("areas")
def test_schedule_findings_are_not_written_for_a_level_before_merge(world: World) -> None:
    results = world.produce(SCHEDULE_LEVEL)
    smoke = next(result for result in results if result["check"] == "smoke")
    body = {name: value for name, value in smoke.items() if name != "signature"}
    body.update(trigger="phase-verify", levels=["gated"], criterion_id="gated-smoke")
    write_bundle(world.bundle, sign_bundle([body], world.key))
    world.ingested()
    assert world.findings() == []
    world.produce(SCHEDULE_LEVEL)
    world.ingested()
    world.assert_on_area(NIGHTLY_AREA)


def _store_command(world: World, monkeypatch: pytest.MonkeyPatch, *argv: str) -> str:
    monkeypatch.chdir(world.store)
    code = cli.main(list(argv))
    captured = world.capsys.readouterr()
    assert code == 0, captured.err
    return captured.out


@pytest.mark.parametrize("effort", [{}, {"effort": ""}], ids=["absent", "empty"])
def test_schedule_finding_without_an_effort_is_readable_everywhere(
    world: World, monkeypatch: pytest.MonkeyPatch, effort: JsonObject
) -> None:
    world.area(NIGHTLY_AREA)
    create(
        open_store(world.store),
        FINDING_TYPE,
        NIGHTLY_AREA,
        {
            "claim": "Nightly smoke failed",
            "basis": "b",
            "invalidated_when": "i",
            "needs": "human",
            "area": NIGHTLY_AREA,
            **effort,
        },
    )
    handoff = _store_command(world, monkeypatch, "handoff")
    section = handoff.split(f"## area {NIGHTLY_AREA}\n")[1].split("\n## ")[0]
    assert "Nightly smoke failed" in section
    assert "\n## \n" not in handoff
    for argv in (["status"], ["store", "scan"], ["view", "status"], ["view", "verification"]):
        _store_command(world, monkeypatch, *argv)
    project = open_store(world.store)
    labels = [label for label, _ in hook_handoff_sections(project.records())]
    assert f"area {NIGHTLY_AREA}" in labels
    snapshot = with_landing(project, load_snapshot(project), {})
    assert [item for view in snapshot.efforts for item in view.needs_you] == []
    assert load_work_snapshot(project).efforts
    assert project.validate() == []

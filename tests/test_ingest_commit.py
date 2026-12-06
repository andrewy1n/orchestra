from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, overload

import pytest
from canon_support import create, make_project
from quarantine_support import temporary_key

from orchestra import cli
from orchestra.canon.project import open_store
from orchestra.canon.types import JsonObject
from orchestra.stage import ingest as stage_ingest
from orchestra.tools import Git
from orchestra.tuner.evidence.check_signing import sign_result
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE, FINDING_TYPE

POST_MERGE = "post-merge.yml"
SCHEDULE = "nightly.yml"
ARTIFACT = "tuner-bundle"

CHECKS = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[checks.good]
kind = "static"
command = "true"

[checks.bad]
kind = "static"
command = "false"

[levels.nightly]
trigger = "schedule"
budget = 60
area = "levels"
checks = ["good", "bad"]
"""

WORKFLOWS = f"""
[ci.workflows]
post-merge = ".github/workflows/{POST_MERGE}"
schedule = ".github/workflows/{SCHEDULE}"
"""


@pytest.fixture(autouse=True)
def _unpinned_store(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CANON_STORE", "ORCHESTRA_STORE"):
        monkeypatch.delenv(name, raising=False)


@dataclass
class Artifact:
    name: str = ARTIFACT
    files: dict[str, bytes] = field(default_factory=lambda: {})
    links: dict[str, Path] = field(default_factory=lambda: {})
    fifos: tuple[str, ...] = ()
    expired: bool = False


@dataclass
class WorkflowRun:
    number: int
    workflow: str = POST_MERGE
    status: str = "completed"
    conclusion: str = "success"
    artifacts: list[Artifact] = field(default_factory=lambda: [])


def _flag(argv: Sequence[str], name: str) -> str:
    return argv[argv.index(name) + 1]


class FakeGh:
    def __init__(self) -> None:
        self.runs: list[WorkflowRun] = []
        self.calls: list[tuple[str, ...]] = []
        self.directories: list[Path] = []
        self.failures: dict[str, str] = {}
        self.outputs: dict[str, str] = {}
        self.missing = False

    @overload
    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        input: str | None,
        timeout: float | None,
        capture_output: bool,
        text: Literal[True],
        check: bool,
        env: Mapping[str, str] | None,
    ) -> subprocess.CompletedProcess[str]: ...

    @overload
    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        input: bytes | None,
        timeout: float | None,
        capture_output: bool,
        text: Literal[False],
        check: bool,
        env: Mapping[str, str] | None,
    ) -> subprocess.CompletedProcess[bytes]: ...

    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        input: str | bytes | None,
        timeout: float | None,
        capture_output: bool,
        text: bool,
        check: bool,
        env: Mapping[str, str] | None,
    ) -> subprocess.CompletedProcess[str] | subprocess.CompletedProcess[bytes]:
        if self.missing:
            raise FileNotFoundError("gh")
        call = tuple(argv)
        self.calls.append(call)
        code, out, err = self._answer(call)
        if text:
            return subprocess.CompletedProcess(list(call), code, out, err)
        return subprocess.CompletedProcess(list(call), code, out.encode(), err.encode())

    def _answer(self, call: tuple[str, ...]) -> tuple[int, str, str]:
        assert call[0] == "gh", call
        if call[1] == "--version":
            return 0, "gh version 2.50.0 (2024-06-01)\n", ""
        step = "api" if call[1] == "api" else " ".join(call[1:3])
        if step in self.failures:
            return 1, "", self.failures[step]
        if step in self.outputs:
            return 0, self.outputs[step], ""
        if step == "run list":
            return 0, self._list(call), ""
        if step == "api":
            return 0, self._artifacts(call), ""
        if step == "run download":
            self._download(call)
            return 0, "", ""
        raise AssertionError(f"unscripted call: {list(call)}")

    def _list(self, call: tuple[str, ...]) -> str:
        workflow = _flag(call, "--workflow")
        return json.dumps(
            [
                {"databaseId": run.number, "status": run.status, "conclusion": run.conclusion}
                for run in self.runs
                if run.workflow == workflow
            ]
        )

    def _run(self, number: int) -> WorkflowRun:
        return next(run for run in self.runs if run.number == number)

    def _artifacts(self, call: tuple[str, ...]) -> str:
        path = next(argument for argument in call if "/actions/runs/" in argument)
        number = int(path.split("/actions/runs/")[1].split("/")[0])
        artifacts = [
            {"name": item.name, "expired": item.expired} for item in self._run(number).artifacts
        ]
        return json.dumps({"total_count": len(artifacts), "artifacts": artifacts})

    def _download(self, call: tuple[str, ...]) -> None:
        run = self._run(int(call[3]))
        name = _flag(call, "--name")
        artifact = next(item for item in run.artifacts if item.name == name)
        assert not artifact.expired, "an expired artifact cannot be downloaded"
        directory = Path(_flag(call, "--dir"))
        assert not directory.exists() or not any(directory.iterdir()), "directory is not new"
        directory.mkdir(parents=True, exist_ok=True)
        self.directories.append(directory)
        for relative, content in artifact.files.items():
            path = directory / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        for relative, target in artifact.links.items():
            (directory / relative).symlink_to(target)
        for relative in artifact.fifos:
            os.mkfifo(directory / relative)

    def steps(self, first: str, second: str) -> list[tuple[str, ...]]:
        return [call for call in self.calls if call[1:3] == (first, second)]


def _git(root: Path, *args: str) -> str:
    return Git(root).text(*args)


def _commit(root: Path) -> str:
    _git(root, "add", "-A", "-f")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c", "--allow-empty")
    return _git(root, "rev-parse", "HEAD")


def _bundle(results: Sequence[JsonObject]) -> bytes:
    return json.dumps(list(results)).encode()


def _identity(payload: JsonObject) -> str:
    return json.dumps(payload, sort_keys=True)


def _sorted(payloads: Sequence[JsonObject]) -> list[JsonObject]:
    return sorted(payloads, key=_identity)


@dataclass
class World:
    repo: Path
    store: Path
    scratch: Path
    key: Path
    stranger: Path
    sha: str
    gh: FakeGh
    capsys: pytest.CaptureFixture[str]

    def produce(self, key: Path | None = None) -> list[JsonObject]:
        path = self.scratch / "produced.json"
        argv = ["levels", "run", "--cwd", str(self.repo), "--level", "nightly"]
        cli.main([*argv, "--bundle", str(path), "--key", str(key or self.key)])
        self.capsys.readouterr()
        results: list[JsonObject] = json.loads(path.read_text(encoding="utf-8"))
        assert [result["revision"] for result in results] == [self.sha, self.sha]
        return results

    def resigned(self, payload: JsonObject, changes: JsonObject) -> JsonObject:
        body = {name: value for name, value in payload.items() if name != "signature"}
        body.update(changes)
        return {**body, "signature": sign_result(body, self.key)}

    def publish(self, *artifacts: Artifact, workflow: str = POST_MERGE) -> WorkflowRun:
        run = WorkflowRun(101 + len(self.gh.runs), workflow, artifacts=list(artifacts))
        self.gh.runs.append(run)
        return run

    def publish_results(self, results: Sequence[JsonObject]) -> WorkflowRun:
        return self.publish(Artifact(files={"bundle.json": _bundle(results)}))

    def command(self, *argv: str) -> tuple[int, str]:
        location = ["--cwd", str(self.repo), "--store", str(self.store)]
        code = cli.main(["verify", "ingest", *argv, *location])
        return code, self.capsys.readouterr().err

    def ingest(self, sha: str | None = None) -> tuple[int, str]:
        return self.command("--commit", sha or self.sha)

    def payloads(self) -> list[JsonObject]:
        records = open_store(self.store).list(CHECK_RUN_TYPE)
        return sorted((record["payload"] for record in records), key=_identity)

    def assert_written(self, expected: Sequence[JsonObject]) -> None:
        code, err = self.ingest()
        assert code == 0, err
        assert self.payloads() == _sorted(expected)

    def assert_failed(self, *reasons: str, sha: str | None = None) -> None:
        code, err = self.ingest(sha)
        assert code == 1, err
        for reason in reasons:
            assert reason in err
        assert self.payloads() == []


def _make_world(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    config: str,
) -> World:
    key = temporary_key(tmp_path / "keys")
    stranger = temporary_key(tmp_path / "stranger")
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "orchestra.toml").write_text(config, encoding="utf-8")
    signers = repo / ".tuner" / "allowed_signers"
    signers.parent.mkdir()
    kind, blob = key.with_suffix(".pub").read_text(encoding="utf-8").split()[:2]
    signers.write_text(f'ci namespaces="tuner-check" {kind} {blob}\n', encoding="utf-8")
    sha = _commit(repo)
    store = tmp_path / "store"
    create(make_project(store), "composer:area", "levels", {"title": "Levels"})
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    gh = FakeGh()
    monkeypatch.setattr(stage_ingest, "gh_run", gh)
    return World(repo, store, scratch, key, stranger, sha, gh, capsys)


@pytest.fixture
def world(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> World:
    return _make_world(tmp_path, capsys, monkeypatch, CHECKS + WORKFLOWS)


def test_the_bundle_of_a_commit_writes_each_payload_unchanged(world: World) -> None:
    results = world.produce()
    world.publish_results(results)
    world.assert_written(results)


def test_a_commit_ingest_writes_a_finding_for_a_blocking_failure(world: World) -> None:
    world.publish_results(world.produce())
    code, err = world.ingest()
    assert code == 0, err
    findings = open_store(world.store).list(FINDING_TYPE)
    assert [record["subject"] for record in findings] == ["levels"]


def test_each_configured_workflow_is_asked_for_the_full_commit_sha(world: World) -> None:
    world.publish_results(world.produce())
    code, err = world.ingest()
    assert code == 0, err
    listed = world.gh.steps("run", "list")
    assert sorted(_flag(call, "--workflow") for call in listed) == [SCHEDULE, POST_MERGE]
    assert [_flag(call, "--commit") for call in listed] == [world.sha, world.sha]


def test_bundles_of_every_run_and_artifact_are_written(world: World) -> None:
    good, bad = world.produce()
    third = world.resigned(good, {"duration_s": 12.5})
    world.publish(
        Artifact(f"{ARTIFACT}-a", {"bundle.json": _bundle([good])}),
        Artifact(f"{ARTIFACT}-b", {"bundle.json": _bundle([bad])}),
    )
    world.publish(Artifact(files={"bundle.json": _bundle([third])}), workflow=SCHEDULE)
    world.assert_written([good, bad, third])


def test_a_failed_run_still_gives_its_bundle(world: World) -> None:
    results = world.produce()
    world.publish_results(results).conclusion = "failure"
    world.assert_written(results)


def test_every_json_file_in_an_artifact_is_read_and_other_files_are_not(world: World) -> None:
    good, bad = world.produce()
    world.publish(
        Artifact(
            files={
                "bundle.json": _bundle([good]),
                "nested/deeper/more.json": _bundle([bad]),
                "notes.txt": b"not a bundle",
            }
        )
    )
    world.assert_written([good, bad])


def test_other_artifacts_are_not_downloaded(world: World) -> None:
    results = world.produce()
    world.publish(
        Artifact("playwright-traces", {"trace.json": b"not a bundle"}),
        Artifact(files={"bundle.json": _bundle(results)}),
    )
    world.assert_written(results)
    assert [_flag(call, "--name") for call in world.gh.steps("run", "download")] == [ARTIFACT]


def test_an_unfinished_run_is_ignored_beside_a_finished_one(world: World) -> None:
    results = world.produce()
    world.publish(
        Artifact(files={"bundle.json": b"half"}), workflow=SCHEDULE
    ).status = "in_progress"
    world.publish_results(results)
    world.assert_written(results)


def test_downloads_go_to_a_new_temporary_directory_that_is_removed(world: World) -> None:
    world.publish_results(world.produce())
    for _ in range(2):
        code, err = world.ingest()
        assert code == 0, err
    assert len(world.gh.directories) == 2
    first, second = world.gh.directories
    assert first != second
    for directory in (first, second):
        assert not directory.is_relative_to(world.repo)
        assert not directory.exists()


def test_a_result_in_two_bundles_is_written_once(world: World) -> None:
    good, bad = world.produce()
    world.publish_results([good])
    world.publish_results([good, bad])
    world.assert_written([good, bad])


def test_a_commit_ingested_twice_writes_no_duplicate(world: World) -> None:
    results = world.produce()
    world.publish_results(results)
    assert world.ingest()[0] == 0
    world.assert_written(results)


def test_the_land_repository_is_used_for_every_gh_call(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    config = CHECKS + WORKFLOWS + '\n[land.config]\nrepository = "acme/widgets"\n'
    world = _make_world(tmp_path, capsys, monkeypatch, config)
    results = world.produce()
    world.publish_results(results)
    world.assert_written(results)
    for call in (*world.gh.steps("run", "list"), *world.gh.steps("run", "download")):
        assert _flag(call, "-R") == "acme/widgets"
    api = [call for call in world.gh.calls if call[1] == "api"]
    assert api
    assert all(any("repos/acme/widgets/actions/runs/" in part for part in call) for call in api)


def test_a_result_of_another_revision_refuses_every_bundle(world: World) -> None:
    good, bad = world.produce()
    other = "0" * 40
    world.publish_results([good])
    world.publish_results([world.resigned(bad, {"revision": other})])
    world.assert_failed("bundle refused", other)


def test_one_bundle_from_an_unknown_key_refuses_every_bundle(world: World) -> None:
    good, _ = world.produce()
    _, untrusted = world.produce(world.stranger)
    world.publish_results([good])
    world.publish_results([untrusted])
    world.assert_failed("bundle refused", "allowed signer")


@pytest.mark.parametrize("content", [b"not json", b"[]", b"{}", b"\xff\xfe"])
def test_one_malformed_bundle_refuses_every_bundle(world: World, content: bytes) -> None:
    good, _ = world.produce()
    world.publish_results([good])
    world.publish(Artifact(files={"bundle.json": content}))
    world.assert_failed("bundle refused")


def test_one_invalid_check_run_refuses_every_bundle(world: World) -> None:
    good, bad = world.produce()
    world.publish_results([good])
    world.publish_results([world.resigned(bad, {"result": "maybe"})])
    world.assert_failed("bundle refused")


def test_a_linked_file_outside_the_directory_is_not_read(world: World) -> None:
    results = world.produce()
    outside = world.scratch / "outside.json"
    outside.write_bytes(_bundle(results))
    world.publish(Artifact(links={"bundle.json": outside}))
    world.assert_failed("no JSON file")


def test_a_linked_directory_is_not_followed(world: World) -> None:
    results = world.produce()
    outside = world.scratch / "outside"
    outside.mkdir()
    (outside / "bundle.json").write_bytes(_bundle(results))
    world.publish(Artifact(links={"linked": outside}))
    world.assert_failed("no JSON file")


def test_a_pipe_named_like_a_bundle_is_not_read(world: World) -> None:
    results = world.produce()
    world.publish(Artifact(files={"bundle.json": _bundle(results)}, fifos=("pipe.json",)))
    world.assert_written(results)


def test_one_artifact_without_a_json_file_writes_nothing(world: World) -> None:
    world.publish_results(world.produce())
    world.publish(Artifact(f"{ARTIFACT}-empty", {"notes.txt": b"nothing"}))
    world.assert_failed("no JSON file", f"{ARTIFACT}-empty")


def test_a_commit_without_a_run_fails(world: World) -> None:
    world.assert_failed("no finished run", world.sha)


def test_a_commit_with_only_unfinished_runs_fails(world: World) -> None:
    world.publish_results(world.produce()).status = "in_progress"
    world.assert_failed("no finished run", world.sha)
    assert world.gh.steps("run", "download") == []


@pytest.mark.parametrize("names", [(), ("playwright-traces",)], ids=["none", "unrelated"])
def test_runs_without_a_bundle_artifact_fail(world: World, names: tuple[str, ...]) -> None:
    world.publish(*(Artifact(name) for name in names))
    world.assert_failed("no tuner-bundle artifact", world.sha)


def test_one_expired_bundle_artifact_writes_nothing(world: World) -> None:
    world.publish_results(world.produce())
    world.publish(Artifact(f"{ARTIFACT}-old", expired=True))
    world.assert_failed("expired", f"{ARTIFACT}-old")


@pytest.mark.parametrize("step", ["run list", "api", "run download"])
def test_a_gh_error_fails_with_its_reason(world: World, step: str) -> None:
    world.publish_results(world.produce())
    world.gh.failures[step] = "HTTP 502: Bad Gateway"
    world.assert_failed("HTTP 502: Bad Gateway")


def test_a_missing_gh_executable_fails_with_its_reason(world: World) -> None:
    world.gh.missing = True
    world.assert_failed("cannot run gh")


@pytest.mark.parametrize(
    ("step", "output"),
    [
        ("run list", "not json"),
        ("run list", "{}"),
        ("run list", '[{"status": "completed"}]'),
        ("api", "[]"),
        ("api", '{"total_count": 1, "artifacts": [{"name": "tuner-bundle"}]}'),
        ("api", '{"total_count": 101, "artifacts": []}'),
        ("run list", json.dumps([{"databaseId": 101, "status": "completed"}] * 100)),
    ],
    ids=[
        "not-json",
        "not-a-list",
        "no-run-id",
        "not-an-object",
        "no-expiry",
        "truncated",
        "run-limit",
    ],
)
def test_an_unexpected_gh_answer_fails(world: World, step: str, output: str) -> None:
    world.publish_results(world.produce())
    world.gh.outputs[step] = output
    world.assert_failed("gh")


def test_a_project_without_ci_workflows_fails_before_gh(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _make_world(tmp_path, capsys, monkeypatch, CHECKS)
    world.assert_failed("ci.workflows")
    assert world.gh.calls == []


@pytest.mark.parametrize("sha", ["HEAD", "abc1234", "g" * 40, "--help"])
def test_anything_but_a_full_commit_sha_fails_before_gh(world: World, sha: str) -> None:
    code, err = world.command(f"--commit={sha}")
    assert code == 1, err
    assert "full commit sha" in err
    assert world.gh.calls == []


def test_commit_and_bundle_cannot_be_combined(world: World) -> None:
    with pytest.raises(SystemExit) as stopped:
        world.command("--commit", world.sha, "--bundle", "x.json")
    assert stopped.value.code == 2
    assert "not allowed with argument" in world.capsys.readouterr().err
    assert world.gh.calls == []


def test_ingest_needs_a_commit_or_a_bundle(world: World) -> None:
    with pytest.raises(SystemExit) as stopped:
        world.command()
    assert stopped.value.code == 2
    assert "one of the arguments --bundle --commit is required" in world.capsys.readouterr().err

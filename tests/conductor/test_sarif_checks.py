from __future__ import annotations

import json
import shlex
import tempfile
from collections.abc import Sequence
from pathlib import Path

import pytest

from orchestra.conductor.verification.levels import run_trigger
from orchestra.conductor.verification.levels.edit import run_edit
from orchestra.conductor.verification.levels.runner import CheckOutcome, TriggerRun
from orchestra.tools import Git
from orchestra.tuner.evidence.sarif import (
    Baseline,
    BaselineEntry,
    baseline_of,
    baseline_path,
    parse_sarif,
    render_baseline,
)

CHECK = "lint"
GONE = {"gone-b:1": BaselineEntry("r-b", "b.py"), "gone-a:1": BaselineEntry("r-a", "a.py")}


def _report(*lines: int) -> str:
    results = [
        {
            "ruleId": "no-print",
            "locations": [
                {
                    "physicalLocation": {
                        "artifactLocation": {"uri": "a.py"},
                        "region": {"startLine": line, "snippet": {"text": f"print({line})"}},
                    }
                }
            ],
        }
        for line in lines
    ]
    return json.dumps({"version": "2.1.0", "runs": [{"results": results}]})


def _fingerprints(text: str) -> tuple[str, ...]:
    return tuple(finding.fingerprint for finding in parse_sarif(text))


class Project:
    def __init__(self, base: Path) -> None:
        self.root = base / "repo"
        self.root.mkdir()
        Git(self.root).run("init", "-q")
        self.report = base / "report.sarif"
        self.report.write_text(_report(), encoding="utf-8")

    def emit(self, exit_code: int = 0) -> str:
        return f"cp {shlex.quote(str(self.report))} {{sarif}}; exit {exit_code}"

    def configure(
        self,
        command: str,
        *,
        trigger: str = "land",
        ok_exit_codes: Sequence[int] | None = None,
        scope: str | None = None,
        timeout: int | None = None,
    ) -> None:
        lines = [
            "[verify.unit]",
            'runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]',
            "",
            f"[checks.{CHECK}]",
            'kind = "static"',
            f'command = """{command}"""',
            "sarif = true",
            f"ok_exit_codes = {list((0, 1) if ok_exit_codes is None else ok_exit_codes)}",
        ]
        if scope is not None:
            lines.append(f'scope = ["{scope}"]')
        if timeout is not None:
            lines.append(f"timeout = {timeout}")
        lines += ["", "[levels.lvl]", f'trigger = "{trigger}"', "budget = 60"]
        lines.append(f'checks = ["{CHECK}"]')
        (self.root / "orchestra.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def hold(self, text: str, extra: dict[str, BaselineEntry] | None = None) -> None:
        held = baseline_of(CHECK, parse_sarif(text)).fingerprints
        self.write_baseline(render_baseline(Baseline(CHECK, {**held, **(extra or {})})))

    def write_baseline(self, text: str) -> None:
        path = baseline_path(self.root, CHECK)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    @property
    def kept(self) -> Path:
        return self.root / ".suite" / "sarif" / f"{CHECK}.sarif"

    def run(self, trigger: str = "land", *, base: str | None = None) -> CheckOutcome:
        return _only(run_trigger(self.root, trigger, "", base=base))


def _only(run: TriggerRun) -> CheckOutcome:
    (outcome,) = run.outcomes
    return outcome


@pytest.fixture()
def project(tmp_path: Path) -> Project:
    return Project(tmp_path)


@pytest.mark.parametrize("exit_code", [0, 1])
def test_new_finding_fails_whatever_the_ok_exit_code(project: Project, exit_code: int) -> None:
    text = _report(7)
    project.report.write_text(text, encoding="utf-8")
    project.configure(project.emit(exit_code))
    outcome = project.run()
    assert outcome.status == "fail"
    assert outcome.exit_code == exit_code
    assert outcome.new_findings == 1
    assert outcome.new_fingerprints == _fingerprints(text)
    assert "no-print" in outcome.reason
    assert "a.py:7" in outcome.reason


def test_only_the_new_finding_is_reported_beside_a_baseline(project: Project) -> None:
    project.hold(_report(1))
    project.report.write_text(_report(1, 2), encoding="utf-8")
    project.configure(project.emit(1))
    outcome = project.run()
    assert outcome.status == "fail"
    assert outcome.new_findings == 1
    assert outcome.new_fingerprints == _fingerprints(_report(2))


@pytest.mark.parametrize("exit_code", [2, 127])
def test_crash_exit_code_fails_even_with_no_new_finding(project: Project, exit_code: int) -> None:
    project.report.write_text(_report(1), encoding="utf-8")
    project.hold(_report(1))
    project.configure(project.emit(exit_code))
    outcome = project.run()
    assert outcome.status == "fail"
    assert outcome.exit_code == exit_code
    assert "ok_exit_codes" in outcome.reason
    assert outcome.new_findings is None


def test_exit_code_zero_outside_declared_codes_fails_without_a_new_finding(
    project: Project,
) -> None:
    project.configure(project.emit(0), ok_exit_codes=[3])
    outcome = project.run()
    assert outcome.status == "fail"
    assert "ok_exit_codes" in outcome.reason


@pytest.mark.parametrize(
    "command",
    [
        pytest.param("true {sarif}", id="missing"),
        pytest.param(": > {sarif}", id="empty"),
        pytest.param("echo not-json > {sarif}", id="not-json"),
        pytest.param("echo '{}' > {sarif}", id="not-sarif"),
        pytest.param("printf '\\\\377' > {sarif}", id="not-utf8"),
        pytest.param("mkdir {sarif}", id="directory"),
    ],
)
def test_unusable_report_fails_with_a_reason_and_no_new_count(
    project: Project, command: str
) -> None:
    project.configure(command)
    outcome = project.run()
    assert outcome.status == "fail"
    assert "sarif" in outcome.reason.lower()
    assert outcome.exit_code == 0
    assert outcome.new_findings is None


@pytest.mark.parametrize(
    "baseline",
    [
        pytest.param("", id="empty"),
        pytest.param("not-json", id="not-json"),
        pytest.param('{"version": 1, "check": "other", "fingerprints": {}}', id="other-check"),
    ],
)
def test_bad_baseline_fails_with_a_reason_and_no_new_count(project: Project, baseline: str) -> None:
    project.write_baseline(baseline)
    project.configure(project.emit())
    outcome = project.run()
    assert outcome.status == "fail"
    assert "sarif" in outcome.reason.lower()
    assert outcome.new_findings is None


def test_each_run_gets_a_new_quoted_report_path(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spaced = tmp_path / "temp dir"
    spaced.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(spaced))
    log = tmp_path / "paths"
    record = f"printf '%s\\\\n' {{sarif}} >> {shlex.quote(str(log))}"
    project.configure(f"test ! -e {{sarif}} && {record} && {project.emit()}")
    assert [project.run().status, project.run().status] == ["pass", "pass"]
    paths = [Path(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert len(set(paths)) == 2
    assert all(path.is_relative_to(spaced) and not path.exists() for path in paths)


@pytest.mark.parametrize("lines", [(), (3,)])
def test_latest_valid_report_is_kept_for_a_new_baseline(
    project: Project, lines: tuple[int, ...]
) -> None:
    project.configure(project.emit())
    project.run()
    text = _report(*lines)
    project.report.write_text(text, encoding="utf-8")
    project.run()
    assert project.kept.exists()
    assert project.kept.read_text(encoding="utf-8") == text


def test_valid_report_is_kept_when_a_bad_baseline_needs_a_new_one(project: Project) -> None:
    project.write_baseline("not-json")
    project.configure(project.emit())
    project.run()
    assert project.kept.exists()
    assert project.kept.read_text(encoding="utf-8") == _report()


@pytest.mark.parametrize(
    "command",
    [
        pytest.param("true {sarif}", id="missing"),
        pytest.param("echo not-json > {sarif}", id="malformed"),
        pytest.param("echo '{}' > {sarif}; exit 2", id="crash"),
        pytest.param("sleep 5; true {sarif}", id="timeout"),
    ],
)
def test_failed_run_without_a_new_valid_report_removes_the_old_copy(
    project: Project, command: str
) -> None:
    project.configure(project.emit())
    project.run()
    assert project.kept.exists()
    project.configure(command, timeout=1)
    assert project.run().status != "pass"
    assert not project.kept.exists()


def test_unavailable_changed_paths_remove_the_copy_before_any_new_run(project: Project) -> None:
    project.configure(project.emit())
    project.run()
    assert project.kept.exists()
    project.configure(project.emit(), trigger="task-close", scope="src/**")
    outcome = project.run("task-close", base="no-such-revision")
    assert outcome.status == "fail"
    assert not project.kept.exists()


def test_skipped_check_keeps_the_copy_until_a_new_run(project: Project) -> None:
    project.configure(project.emit())
    project.run()
    project.configure(project.emit(), trigger="commit", scope="src/**")
    outcome = _only(
        run_trigger(project.root, "commit", "", base=None, changed_paths=("docs/d.md",))
    )
    assert outcome.status == "skip"
    assert project.kept.exists()


def test_edit_level_fails_on_a_new_finding(project: Project) -> None:
    text = _report(7)
    project.report.write_text(text, encoding="utf-8")
    project.configure(project.emit(), trigger="edit")
    (project.root / "a.py").write_text("print(7)\n", encoding="utf-8")
    outcome = _only(run_edit(project.root, Path("a.py")))
    assert outcome.status == "fail"
    assert outcome.new_fingerprints == _fingerprints(text)
    assert "a.py:7" in outcome.reason


def test_edit_level_passes_when_every_finding_is_held(project: Project) -> None:
    project.report.write_text(_report(7), encoding="utf-8")
    project.hold(_report(7))
    project.configure(project.emit(1), trigger="edit")
    (project.root / "a.py").write_text("print(7)\n", encoding="utf-8")
    outcome = _only(run_edit(project.root, Path("a.py")))
    assert outcome.status == "pass"
    assert outcome.new_findings == 0


@pytest.mark.parametrize("exit_code", [0, 1])
def test_check_passes_when_every_finding_is_held(project: Project, exit_code: int) -> None:
    project.report.write_text(_report(1, 2), encoding="utf-8")
    project.hold(_report(1, 2))
    project.configure(project.emit(exit_code))
    outcome = project.run()
    assert outcome.status == "pass"
    assert outcome.exit_code == exit_code
    assert outcome.new_findings == 0
    assert outcome.new_fingerprints == ()
    assert outcome.stale_baseline == ()


def test_declared_exit_code_passes_when_every_finding_is_held(project: Project) -> None:
    project.report.write_text(_report(1), encoding="utf-8")
    project.hold(_report(1))
    project.configure(project.emit(5), ok_exit_codes=[0, 5])
    outcome = project.run()
    assert outcome.status == "pass"
    assert outcome.new_findings == 0


def test_passing_run_lists_stale_baseline_entries(project: Project) -> None:
    project.report.write_text(_report(1), encoding="utf-8")
    project.hold(_report(1), GONE)
    project.configure(project.emit(1))
    outcome = project.run()
    assert outcome.status == "pass"
    assert outcome.stale_baseline == ("gone-a:1", "gone-b:1")


def test_run_with_no_findings_lists_every_entry_as_stale(project: Project) -> None:
    project.hold(_report(1))
    project.configure(project.emit())
    outcome = project.run()
    assert outcome.status == "pass"
    assert outcome.stale_baseline == _fingerprints(_report(1))


def test_failing_run_lists_no_stale_entry(project: Project) -> None:
    project.report.write_text(_report(2), encoding="utf-8")
    project.hold(_report(), GONE)
    project.configure(project.emit())
    outcome = project.run()
    assert outcome.status == "fail"
    assert outcome.new_findings == 1
    assert outcome.stale_baseline == ()


def test_report_with_an_empty_runs_list_never_passes_as_no_new_finding(project: Project) -> None:
    project.report.write_text('{"version": "2.1.0", "runs": []}', encoding="utf-8")
    project.configure(project.emit())
    outcome = project.run()
    assert outcome.status == "fail"
    assert "runs is empty" in outcome.reason
    assert outcome.new_findings is None
    assert not project.kept.exists()


def test_edit_run_is_partial_and_leaves_no_copy_for_a_new_baseline(project: Project) -> None:
    project.configure(project.emit())
    project.run()
    assert project.kept.exists()
    project.configure(f": {{files}}; {project.emit()}", trigger="edit")
    (project.root / "a.py").write_text("print(1)\n", encoding="utf-8")
    assert _only(run_edit(project.root, Path("a.py"))).status == "pass"
    assert not project.kept.exists()


def test_run_narrowed_by_changed_paths_leaves_no_copy_for_a_new_baseline(
    project: Project,
) -> None:
    project.configure(project.emit())
    project.run()
    assert project.kept.exists()
    project.configure(f": {{files}}; {project.emit()}", trigger="commit", scope="src/**")
    outcome = _only(run_trigger(project.root, "commit", "", base=None, changed_paths=("src/a.py",)))
    assert outcome.status == "pass"
    assert not project.kept.exists()


def test_unscoped_run_with_changed_paths_keeps_the_copy_for_a_new_baseline(
    project: Project,
) -> None:
    project.configure(project.emit(), trigger="commit")
    outcome = _only(run_trigger(project.root, "commit", "", base=None, changed_paths=("src/a.py",)))
    assert outcome.status == "pass"
    assert project.kept.exists()


def test_edited_file_name_holding_the_report_placeholder_reaches_the_command_unchanged(
    project: Project, tmp_path: Path
) -> None:
    log = tmp_path / "files"
    record = f"printf '%s' {{files}} > {shlex.quote(str(log))}"
    project.configure(f"{record}; {project.emit()}", trigger="edit")
    name = "new-{sarif}.py"
    (project.root / name).write_text("x\n", encoding="utf-8")
    assert _only(run_edit(project.root, Path(name))).status == "pass"
    assert log.read_text(encoding="utf-8") == name

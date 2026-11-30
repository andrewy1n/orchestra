from collections.abc import Mapping
from pathlib import Path

from tests.workflow_policy import POLICY_EXCEPTIONS, PolicyException, Rule, load_workflows, problems

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"

Exceptions = Mapping[tuple[str, str, str], PolicyException]

CONTINUE_ON_ERROR = """\
on: push
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - name: Flaky
        run: make flaky
        continue-on-error: true
"""

JOB_CONTINUE_ON_ERROR = """\
on: push
jobs:
  build:
    runs-on: ubuntu-latest
    continue-on-error: true
    steps:
      - name: Fine
        run: make ok
"""

EXPLICIT_FALSE = """\
on: push
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - name: Strict
        run: make strict
        continue-on-error: false
"""

SEMGREP_NO_ERROR = """\
on: push
jobs:
  scan:
    runs-on: ubuntu-latest
    steps:
      - name: Scan
        run: semgrep scan --metrics=off --config .semgrep/blocking
"""

SEMGREP_WITH_ERROR = """\
on: push
jobs:
  scan:
    runs-on: ubuntu-latest
    steps:
      - name: Scan
        run: semgrep scan --metrics=off --error --config .semgrep/blocking
"""

SEMGREP_TEST_RUN = """\
on: push
jobs:
  scan:
    runs-on: ubuntu-latest
    steps:
      - name: Test rules
        run: semgrep scan --metrics=off --test --config .semgrep/blocking .semgrep/tests
"""

SEMGREP_UVX_NO_ERROR = """\
on: push
jobs:
  scan:
    runs-on: ubuntu-latest
    steps:
      - name: Scan
        run: uvx semgrep@1.186.0 scan --config x
"""

FAILURE_NO_OUTCOME = """\
on: push
jobs:
  report:
    runs-on: ubuntu-latest
    steps:
      - name: Notify
        if: failure()
        run: echo failed
"""

FAILURE_WITH_OUTCOME = """\
on: push
jobs:
  report:
    runs-on: ubuntu-latest
    steps:
      - id: tests
        name: Tests
        run: make test
      - name: Notify
        if: failure() && steps.tests.outcome == 'failure'
        run: echo failed
"""

FAILURE_WITH_CONCLUSION = """\
on: push
jobs:
  report:
    runs-on: ubuntu-latest
    steps:
      - id: tests
        name: Tests
        run: make test
      - name: Notify
        if: ${{ failure() && steps.tests.conclusion == 'failure' }}
        run: echo failed
"""

CLEAN = """\
on: push
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - name: Build
        run: make build
"""

SEMGREP_KEY = ("scan.yml", "scan", "Scan")
CONTINUE_KEY = ("flaky.yml", "build", "Flaky")


def entry(rule: Rule, reason: str = "advisory by design") -> PolicyException:
    return {"rule": rule, "reason": reason}


def run(name: str, text: str, exceptions: Exceptions | None = None) -> list[str]:
    return problems({name: text}, exceptions or {})


def test_step_continue_on_error_fails() -> None:
    found = run("flaky.yml", CONTINUE_ON_ERROR)
    assert len(found) == 1
    assert "R7" in found[0]
    assert "flaky.yml" in found[0]


def test_job_continue_on_error_fails() -> None:
    found = run("flaky.yml", JOB_CONTINUE_ON_ERROR)
    assert len(found) == 1
    assert "R7" in found[0]


def test_continue_on_error_false_passes() -> None:
    assert run("strict.yml", EXPLICIT_FALSE) == []


def test_semgrep_without_error_flag_fails() -> None:
    found = run("scan.yml", SEMGREP_NO_ERROR)
    assert len(found) == 1
    assert "R8" in found[0]


def test_semgrep_without_error_flag_fails_for_uvx_form() -> None:
    found = run("scan.yml", SEMGREP_UVX_NO_ERROR)
    assert len(found) == 1
    assert "R8" in found[0]


def test_semgrep_with_error_flag_passes() -> None:
    assert run("scan.yml", SEMGREP_WITH_ERROR) == []


def test_semgrep_test_run_passes_without_error_flag() -> None:
    assert run("scan.yml", SEMGREP_TEST_RUN) == []


def test_failure_without_step_outcome_fails() -> None:
    found = run("report.yml", FAILURE_NO_OUTCOME)
    assert len(found) == 1
    assert "R9" in found[0]


def test_failure_with_step_outcome_passes() -> None:
    assert run("report.yml", FAILURE_WITH_OUTCOME) == []


def test_failure_with_step_conclusion_passes() -> None:
    assert run("report.yml", FAILURE_WITH_CONCLUSION) == []


def test_clean_workflow_passes() -> None:
    assert run("clean.yml", CLEAN) == []


def test_named_exception_is_accepted_for_semgrep() -> None:
    exceptions: Exceptions = {SEMGREP_KEY: entry("R8")}
    assert run("scan.yml", SEMGREP_NO_ERROR, exceptions) == []


def test_named_exception_is_accepted_for_continue_on_error() -> None:
    exceptions: Exceptions = {CONTINUE_KEY: entry("R7")}
    assert run("flaky.yml", CONTINUE_ON_ERROR, exceptions) == []


def test_named_exception_is_accepted_for_failure_condition() -> None:
    exceptions: Exceptions = {("report.yml", "report", "Notify"): entry("R9")}
    assert run("report.yml", FAILURE_NO_OUTCOME, exceptions) == []


def test_named_exception_for_other_rule_does_not_excuse_step() -> None:
    exceptions: Exceptions = {SEMGREP_KEY: entry("R7")}
    found = run("scan.yml", SEMGREP_NO_ERROR, exceptions)
    assert any("R8" in item for item in found)


def test_named_exception_for_other_step_does_not_excuse_step() -> None:
    exceptions: Exceptions = {("scan.yml", "scan", "Other"): entry("R8")}
    found = run("scan.yml", SEMGREP_NO_ERROR, exceptions)
    assert any("R8" in item for item in found)


def test_stale_exception_fails() -> None:
    exceptions: Exceptions = {("clean.yml", "build", "Build"): entry("R8")}
    found = run("clean.yml", CLEAN, exceptions)
    assert len(found) == 1
    assert "stale" in found[0]


def test_stale_exception_fails_when_step_passes_rule() -> None:
    exceptions: Exceptions = {SEMGREP_KEY: entry("R8")}
    found = run("scan.yml", SEMGREP_WITH_ERROR, exceptions)
    assert any("stale" in item for item in found)


def test_exception_without_reason_fails() -> None:
    exceptions: Exceptions = {SEMGREP_KEY: entry("R8", "")}
    found = run("scan.yml", SEMGREP_NO_ERROR, exceptions)
    assert any("reason" in item for item in found)


def test_exception_with_blank_reason_fails() -> None:
    exceptions: Exceptions = {SEMGREP_KEY: entry("R8", "   ")}
    found = run("scan.yml", SEMGREP_NO_ERROR, exceptions)
    assert any("reason" in item for item in found)


def test_policy_exceptions_table_states_a_reason_for_each_entry() -> None:
    assert POLICY_EXCEPTIONS
    for key, value in POLICY_EXCEPTIONS.items():
        assert value["reason"].strip(), key


def test_policy_exceptions_table_lists_the_advisory_semgrep_step() -> None:
    advisory = [
        key
        for key, value in POLICY_EXCEPTIONS.items()
        if key[0] == "ci.yml" and value["rule"] == "R8"
    ]
    assert len(advisory) == 1


def test_real_workflow_files_satisfy_policy() -> None:
    texts = load_workflows(WORKFLOWS)
    assert "ci.yml" in texts
    assert problems(texts, POLICY_EXCEPTIONS) == []

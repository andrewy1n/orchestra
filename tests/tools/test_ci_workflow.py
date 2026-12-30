import re
from pathlib import Path

import pytest

from orchestra.config.project_config import load_project_config

ROOT = Path(__file__).resolve().parent.parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
CI = WORKFLOWS / "ci.yml"
POST_MERGE = WORKFLOWS / "post-merge.yml"
TEST_JOBS = (
    "test-canon",
    "test-tuner",
    "test-guards",
    "test-conductor",
    "test-deliver",
    "test-skills",
    "test-stage-views",
    "test-score",
    "test-composer",
    "test-dashboard",
    "test-tools",
    "test-installer",
    "test-evals",
    "test-contracts",
    "test-integration",
    "test-packaging",
)
SEMGREP = "uvx semgrep@1.186.0 scan --metrics=off --disable-version-check"
SEMGREP_COMMANDS = [
    f"{SEMGREP} --strict --test --config .semgrep/blocking .semgrep/tests/blocking",
    f"{SEMGREP} --strict --test --config .semgrep/vendor .semgrep/tests/vendor",
    f"{SEMGREP} --strict --test --config .semgrep/assertions .semgrep/tests/assertions",
    "uv run orchestra levels run --check semgrep-assertion-baseline",
    f"{SEMGREP} --error --strict --config .semgrep/blocking --config .semgrep/vendor/secrets.yml",
]


def load():
    assert CI.is_file(), "missing .github/workflows/ci.yml"
    yaml = pytest.importorskip("yaml")
    data = yaml.safe_load(CI.read_text())
    assert isinstance(data, dict), "ci.yml is not a mapping"
    return data


def triggers():
    return load()[True]


def jobs():
    return load()["jobs"]


def job(name):
    found = jobs()
    assert name in found, f"missing job {name}"
    return found[name]


def run_lines(name):
    lines = []
    for step in job(name).get("steps", []):
        if "run" in step:
            lines.extend(line.strip() for line in step["run"].splitlines() if line.strip())
    return lines


def all_run_lines():
    return [line for name in jobs() for line in run_lines(name)]


def uses_uv(name):
    return any(
        "uv" in line.split() or line.startswith(("uv ", "uvx ")) for line in run_lines(name)
    ) or any(
        str(step.get("uses", "")).startswith("astral-sh/setup-uv")
        for step in job(name).get("steps", [])
    )


def runs_only_npm(name):
    lines = run_lines(name)
    return bool(lines) and all(line.startswith("npm ") for line in lines)


def setup_uv_steps(name):
    return [
        step
        for step in job(name).get("steps", [])
        if str(step.get("uses", "")).startswith("astral-sh/setup-uv")
    ]


def runs_pinned_semgrep_job(name: str) -> bool:
    spec = job(name)
    if "container" in spec:
        return False
    steps = spec.get("steps", [])
    setup = [s for s in steps if str(s.get("uses", "")).startswith("astral-sh/setup-uv@")]
    if (
        len(setup) != 1
        or re.fullmatch(r"astral-sh/setup-uv@[0-9a-f]{40}", setup[0]["uses"]) is None
    ):
        return False
    commands = [
        " ".join(step["run"].replace("\\\n", " ").split()) for step in steps if "run" in step
    ]
    expected = [" ".join(command.replace("\\\n", " ").split()) for command in SEMGREP_COMMANDS]
    return commands == expected


def test_semgrep_runs_rule_tests_and_blocking_scan() -> None:
    assert runs_pinned_semgrep_job("semgrep")
    spec = job("semgrep")
    assert spec["permissions"] == {"contents": "read"}
    checkout = next(
        step for step in spec["steps"] if str(step.get("uses", "")).startswith("actions/checkout@")
    )
    assert re.fullmatch(r"actions/checkout@[0-9a-f]{40}", checkout["uses"])
    assert checkout["with"]["persist-credentials"] is False


@pytest.mark.parametrize("suffix", [" && pip install foo", "; curl example.com", " | sh"])
def test_semgrep_python_exemption_rejects_extra_shell_commands(
    suffix: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = job("semgrep")
    scan = next(step for step in spec["steps"] if step.get("name") == "Scan blocking rules")
    scan["run"] += suffix
    monkeypatch.setattr(__name__ + ".job", lambda _name: spec)

    assert not runs_pinned_semgrep_job("semgrep")


def test_r1_workflow_installs_plugins_and_attests_replay_identity() -> None:
    assert CI.is_file(), "missing .github/workflows/ci.yml"
    verdict = WORKFLOWS / "tuner-verdict.yml"
    assert verdict.is_file()
    yaml = pytest.importorskip("yaml")
    loaded = yaml.safe_load(verdict.read_text())
    assert isinstance(loaded, dict)
    jobs = loaded["jobs"]
    assert isinstance(jobs, dict)
    spec = jobs["verdict-and-attest"]
    assert isinstance(spec, dict)
    steps = spec["steps"]
    assert isinstance(steps, list)
    install_run = _step_run(steps, "name", "Install Orchestra plugin entry points")
    assert install_run.strip() == "python3 -m pip install --user --no-deps -e ."
    verdict_run = _step_run(steps, "id", "verdict")
    assert '"replay_identity": verdict["replay_identity"],' in verdict_run


def test_lint_config_guard_runs_on_pull_requests_and_pushes() -> None:
    trigger = triggers()

    assert "pull_request" in trigger
    assert "push" in trigger


def test_lint_config_guard_is_a_blocking_checks_step() -> None:
    steps = job("checks")["steps"]
    assert isinstance(steps, list)
    checkout = next(
        step
        for step in steps
        if isinstance(step, dict) and step.get("uses") == "actions/checkout@v5"
    )
    assert isinstance(checkout, dict)
    assert checkout.get("with", {}).get("fetch-depth") == 0
    guard = next(
        step
        for step in steps
        if isinstance(step, dict) and step.get("name") == "Check Python type and lint policy"
    )
    assert isinstance(guard, dict)
    assert "continue-on-error" not in guard or guard["continue-on-error"] is False
    run = str(guard.get("run", ""))
    assert "scripts/check_lint_config.py" in run
    assert "--base" not in run
    assert "git rev-parse HEAD^" not in run
    assert set(guard.get("env", {})) == {"PR_BASE", "PUSH_BASE"}


def _step_run(steps: list[object], key: str, value: str) -> str:
    for step in steps:
        if not isinstance(step, dict):
            continue
        if step.get(key) != value:
            continue
        run = step.get("run")
        assert isinstance(run, str), f"step {value} has no run script"
        return run
    raise AssertionError(f"missing step {key}={value}")


def test_r2_runs_on_push_to_main():
    assert "main" in triggers()["push"]["branches"]


def test_r3_runs_on_push_to_phase_branches():
    assert "phase/**" in triggers()["push"]["branches"]


def test_r4_runs_on_pull_request():
    assert "pull_request" in triggers()


def test_r5_runs_on_workflow_dispatch():
    assert "workflow_dispatch" in triggers()


def test_r6_concurrency_cancels_in_progress():
    concurrency = load().get("concurrency")
    assert isinstance(concurrency, dict), "missing top-level concurrency"
    assert concurrency.get("group")
    assert concurrency.get("cancel-in-progress") is True


def test_r7_every_job_sets_timeout_minutes():
    found = jobs()
    assert found
    for name, spec in found.items():
        assert "timeout-minutes" in spec, f"{name} has no timeout-minutes"


def test_r8_every_job_runs_python_3_11():
    found = jobs()
    assert found
    for name in found:
        if not setup_uv_steps(name) and runs_only_npm(name):
            continue
        versions = [
            str(step.get("with", {}).get("python-version")) for step in setup_uv_steps(name)
        ]
        assert versions, f"{name} has no setup-uv step"
        assert all(v == "3.11" for v in versions), f"{name} python-version {versions}"


def test_r9_checks_runs_reviewer_generation_check():
    assert any("uv run python -m installer.agents --check" in line for line in run_lines("checks"))


def test_r10_checks_runs_plugin_name_check():
    assert any("scripts/check_orchestra_plugin_names.py" in line for line in run_lines("checks"))


def test_r11_ci_does_not_read_or_validate_the_live_store():
    assert not any("canon validate" in line for line in all_run_lines())


def test_r12_checks_runs_ruff_check_with_pinned_version():
    assert any(
        re.search(r"ruff(==|@)\d+\.\d+\.\d+\b.*\bcheck\b", line)
        or re.search(r"\bcheck\b.*ruff(==|@)\d+\.\d+\.\d+", line)
        for line in run_lines("checks")
    )


def test_checks_runs_ruff_lint_and_format_with_same_pinned_version() -> None:
    lines = run_lines("checks")
    lint = [line for line in lines if re.search(r"ruff@\d+\.\d+\.\d+ check(?:\s|$)", line)]
    formatting = [line for line in lines if re.search(r"ruff@\d+\.\d+\.\d+.*format --check", line)]
    assert len(lint) == 1
    assert len(formatting) == 1
    lint_match = re.search(r"ruff@\d+\.\d+\.\d+", lint[0])
    format_match = re.search(r"ruff@\d+\.\d+\.\d+", formatting[0])
    assert lint_match is not None and format_match is not None
    assert lint_match.group() == format_match.group()


def test_checks_runs_import_linter_as_a_blocking_step() -> None:
    steps = job("checks")["steps"]
    step = next(
        item
        for item in steps
        if isinstance(item, dict) and item.get("name") == "Check import boundaries"
    )
    assert step.get("run") == "uv run lint-imports --no-cache"
    assert step.get("continue-on-error") is not True


def test_ruff_checks_are_blocking_steps() -> None:
    steps = job("checks")["steps"]
    commands = [
        step
        for step in steps
        if isinstance(step, dict)
        and isinstance(step.get("run"), str)
        and "uvx ruff@0.13.1" in step["run"]
    ]
    assert len(commands) == 2
    assert all(step.get("continue-on-error") is not True for step in commands)


def test_r15_runs_canon_tests():
    assert any(
        "pytest" in line
        and "-n auto" in line
        and "--confcutdir=tests/canon" in line
        and line.endswith("tests/canon")
        for line in all_run_lines()
    )


def test_r16_runs_tuner_tests():
    assert any(
        "pytest" in line
        and "-n auto" in line
        and "--confcutdir=tests/tuner" in line
        and line.endswith("tests/tuner")
        for line in all_run_lines()
    )


def test_split_jobs_report_slow_tests() -> None:
    for name in TEST_JOBS[2:]:
        assert any(
            "pytest" in line
            and "-n auto" in line
            and "--durations=0" in line.split()
            and "--durations-min=1" in line.split()
            for line in run_lines(name)
        ), name


def test_r20_test_jobs_do_not_need_each_other():
    found = jobs()
    for name in TEST_JOBS:
        assert name in found, f"missing job {name}"
        needs = found[name].get("needs") or []
        if isinstance(needs, str):
            needs = [needs]
        assert not set(needs) & set(TEST_JOBS), f"{name} needs {needs}"


def test_r21_uv_jobs_enable_cache():
    found = jobs()
    assert found
    for name in found:
        if not uses_uv(name):
            continue
        steps = setup_uv_steps(name)
        assert steps, f"{name} has no setup-uv step"
        for step in steps:
            assert step.get("with", {}).get("enable-cache") is True, name


def test_mypy_gate_r9_types_job_runs_basedpyright():
    assert any("uv run basedpyright" in line for line in run_lines("types"))


def test_mypy_gate_r10_types_job_is_blocking():
    assert not job("types").get("continue-on-error")


def test_mypy_gate_r11_types_steps_do_not_continue_on_error():
    steps = job("types").get("steps", [])
    checks = [step for step in steps if "basedpyright" in str(step.get("run", ""))]
    assert checks, "types job has no basedpyright step"
    for step in steps:
        assert not step.get("continue-on-error"), step


def test_mypy_gate_r12_no_job_runs_mypy():
    for name in jobs():
        for line in run_lines(name):
            assert "mypy" not in line, f"{name}: {line}"


def _frontend_command_jobs(command: str) -> set[str]:
    return {
        name
        for name in jobs()
        if any(
            step.get("run") == command and step.get("working-directory") == WEB_DIR
            for step in job(name).get("steps", [])
        )
    }


def test_frontend_dist_is_built_only_in_jobs_that_require_it() -> None:
    required = {"web", "wheel", "e2e", "test-packaging"}
    assert _frontend_command_jobs("npm ci") == required
    assert _frontend_command_jobs("npm run build") == required


def test_packaging_job_builds_frontend_before_python_suite() -> None:
    steps = job("test-packaging").get("steps")
    assert isinstance(steps, list)
    node_setup = next(
        (
            index
            for index, step in enumerate(steps)
            if step.get("uses") == "actions/setup-node@a0853c24544627f65ddf259abe73b1d18a591444"
        ),
        None,
    )
    frontend_install = next(
        (
            index
            for index, step in enumerate(steps)
            if step.get("run") == "npm ci" and step.get("working-directory") == WEB_DIR
        ),
        None,
    )
    frontend_build = next(
        (
            index
            for index, step in enumerate(steps)
            if step.get("run") == "npm run build" and step.get("working-directory") == WEB_DIR
        ),
        None,
    )
    python_tests = next(
        (
            index
            for index, step in enumerate(steps)
            if "uv run pytest" in str(step.get("run", ""))
            and "tests/packaging" in str(step.get("run", ""))
        ),
        None,
    )

    assert node_setup is not None
    assert frontend_install is not None
    assert frontend_build is not None
    assert python_tests is not None
    assert node_setup < frontend_install < frontend_build < python_tests


def test_go_toolchain_is_installed_only_for_integration() -> None:
    found = [
        name
        for name, spec in jobs().items()
        if any(
            str(step.get("uses", "")).startswith("actions/setup-go@")
            for step in spec.get("steps", [])
        )
    ]
    assert found == ["test-integration"]


def test_blocking_jobs_do_not_continue_on_error():
    for name, spec in jobs().items():
        assert not spec.get("continue-on-error"), name
        for step in spec.get("steps", []):
            assert not step.get("continue-on-error"), name


def test_no_run_step_ends_with_or_true():
    for line in all_run_lines():
        assert not line.rstrip().endswith("|| true"), line


def test_wheel_smoke_r1_wheel_job_exists():
    assert "wheel" in jobs()


def test_wheel_smoke_r2_wheel_job_is_blocking():
    assert not job("wheel").get("continue-on-error")


def test_wheel_smoke_r3_wheel_steps_do_not_continue_on_error():
    steps = job("wheel").get("steps") or []
    assert isinstance(steps, list), "wheel job steps are not a list"
    for step in steps:
        assert isinstance(step, dict), step
        assert not step.get("continue-on-error"), step


def test_wheel_smoke_r4_wheel_job_runs_script():
    assert "uv run python scripts/wheel_smoke.py" in run_lines("wheel")


WEB_DIR = "dashboard/frontend"
WEB_COMMANDS = ("npm ci", "npm run lint", "npm run check", "npm test", "npm run build")


def _web_steps():
    spec = job("web")
    assert spec.get("continue-on-error", False) is False, "web job can ignore command failures"
    default_dir = spec.get("defaults", {}).get("run", {}).get("working-directory")
    pairs = []
    for step in spec.get("steps", []):
        if "run" not in step:
            continue
        workdir = step.get("working-directory", default_dir)
        for line in step["run"].splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith("cd ") and line[3:].strip().rstrip("/") == WEB_DIR:
                workdir = WEB_DIR
                continue
            if line in WEB_COMMANDS:
                assert "if" not in step, f"{line} can be skipped"
                assert step.get("continue-on-error", False) is False, f"{line} can fail silently"
            pairs.append((line, workdir))
    return pairs


def test_r1_web_job_runs_the_five_commands_in_order():
    pairs = _web_steps()
    commands = [line for line, _ in pairs]
    positions = []
    for command in WEB_COMMANDS:
        assert command in commands, f"web job does not run {command}"
        positions.append(commands.index(command))
    assert positions == sorted(positions), f"web commands out of order: {commands}"
    for command in WEB_COMMANDS:
        workdir = dict(pairs)[command]
        assert workdir is not None and workdir.rstrip("/") == WEB_DIR, (
            f"{command} runs in {workdir}"
        )


def test_zizmor_audit_is_a_separate_advisory_job() -> None:
    path = WORKFLOWS / "zizmor.yml"
    assert path.is_file()
    text = path.read_text()
    assert "zizmorcore/zizmor-action@45d7276c9ca790aabd705e31ca99c6185c3e76dd # v0.8.1" in text
    yaml = pytest.importorskip("yaml")
    loaded = yaml.safe_load(text)
    assert isinstance(loaded, dict)
    assert set(loaded["jobs"]) == {"zizmor"}
    spec = loaded["jobs"]["zizmor"]
    assert isinstance(spec, dict)
    assert not spec.get("continue-on-error")
    assert loaded["permissions"] == {}
    assert spec["permissions"] == {"security-events": "write"}
    steps = spec["steps"]
    assert isinstance(steps, list)
    checkout = next(
        step
        for step in steps
        if isinstance(step, dict) and str(step.get("uses", "")).startswith("actions/checkout@")
    )
    assert checkout["with"]["persist-credentials"] is False
    zizmor_step = next(
        step
        for step in steps
        if isinstance(step, dict) and "zizmor-action@" in str(step.get("uses", ""))
    )
    assert (
        zizmor_step["uses"] == "zizmorcore/zizmor-action@45d7276c9ca790aabd705e31ca99c6185c3e76dd"
    )
    options = zizmor_step["with"]
    assert options["inputs"] == ".github/workflows"
    assert options["version"] == "1.32.0"
    assert options["online-audits"] is True
    assert options["advanced-security"] is True
    assert "zizmor" not in jobs()
    for name, job_spec in jobs().items():
        needs = job_spec.get("needs") or []
        if isinstance(needs, str):
            needs = [needs]
        assert "zizmor" not in needs, name


AUDIT = WORKFLOWS / "dependency-audit.yml"
PINNED_ACTION = re.compile(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}")
PYTHON_AUDIT = "uv audit --locked --preview-features audit"
FRONTEND_AUDIT = "npm audit --package-lock-only"
IGNORE_MARKERS = ("--ignore", "continue-on-error", "|| true")


def load_dependency_audit() -> dict[object, object]:
    assert AUDIT.is_file(), "missing .github/workflows/dependency-audit.yml"
    yaml = pytest.importorskip("yaml")
    loaded = yaml.safe_load(AUDIT.read_text())
    assert isinstance(loaded, dict), "dependency-audit.yml is not a mapping"
    return loaded


def dependency_audit_jobs() -> dict[object, object]:
    jobs = load_dependency_audit()["jobs"]
    assert isinstance(jobs, dict), "dependency-audit.yml jobs is not a mapping"
    return jobs


def dependency_audit_job(name: str) -> dict[object, object]:
    found = dependency_audit_jobs()
    assert name in found, f"missing job {name}"
    spec = found[name]
    assert isinstance(spec, dict), f"job {name} is not a mapping"
    return spec


def dependency_audit_steps(name: str) -> list[object]:
    steps = dependency_audit_job(name).get("steps")
    assert isinstance(steps, list), f"job {name} steps are not a list"
    return steps


def dependency_audit_run_lines(name: str) -> list[str]:
    lines: list[str] = []
    for step in dependency_audit_steps(name):
        if not isinstance(step, dict) or "run" not in step:
            continue
        run = step["run"]
        assert isinstance(run, str), f"job {name} has a non-string run"
        lines.extend(line.strip() for line in run.splitlines() if line.strip())
    return lines


def test_dependency_audit_runs_daily_and_on_request() -> None:
    loaded = load_dependency_audit()
    triggers = loaded[True]
    assert isinstance(triggers, dict), "dependency-audit.yml triggers are not a mapping"
    assert set(triggers) == {"schedule", "workflow_dispatch"}
    schedule = triggers["schedule"]
    assert isinstance(schedule, list) and len(schedule) == 1, schedule
    entry = schedule[0]
    assert isinstance(entry, dict), entry
    cron = str(entry["cron"]).split()
    assert len(cron) == 5 and cron[0].isdigit() and cron[1].isdigit(), cron
    assert cron[2:] == ["*", "*", "*"]


def test_dependency_audit_jobs_are_independent() -> None:
    found = dependency_audit_jobs()
    assert set(found) == {"python", "frontend"}
    for name in ("python", "frontend"):
        spec = dependency_audit_job(name)
        assert "needs" not in spec, f"{name} depends on another job"
        assert not spec.get("continue-on-error"), name
        for step in dependency_audit_steps(name):
            assert isinstance(step, dict), step
            assert not step.get("continue-on-error"), name


def test_dependency_audit_permissions_and_pins() -> None:
    loaded = load_dependency_audit()
    assert loaded["permissions"] == {}
    for name in ("python", "frontend"):
        spec = dependency_audit_job(name)
        assert spec["permissions"] == {"contents": "read"}
        used = [
            step
            for step in dependency_audit_steps(name)
            if isinstance(step, dict) and "uses" in step
        ]
        assert used, f"{name} uses no actions"
        for step in used:
            uses = str(step["uses"])
            assert PINNED_ACTION.fullmatch(uses), uses
            if uses.startswith("actions/checkout@"):
                options = step.get("with")
                assert isinstance(options, dict), step
                assert options.get("persist-credentials") is False


def test_python_job_audits_locked_packages() -> None:
    lines = dependency_audit_run_lines("python")
    assert PYTHON_AUDIT in lines
    text = AUDIT.read_text()
    for marker in IGNORE_MARKERS:
        assert marker not in text
    for line in lines:
        assert "--ignore" not in line, line


def test_frontend_job_audits_package_lock() -> None:
    spec = dependency_audit_job("frontend")
    default_dir = None
    defaults = spec.get("defaults")
    if isinstance(defaults, dict):
        run_defaults = defaults.get("run")
        if isinstance(run_defaults, dict):
            default_dir = run_defaults.get("working-directory")
    matched = False
    for step in dependency_audit_steps("frontend"):
        if not isinstance(step, dict) or "run" not in step:
            continue
        run = step["run"]
        assert isinstance(run, str), run
        lines = [line.strip() for line in run.splitlines() if line.strip()]
        if FRONTEND_AUDIT not in lines:
            continue
        workdir = step.get("working-directory", default_dir)
        assert workdir == WEB_DIR, f"{FRONTEND_AUDIT} runs in {workdir}"
        matched = True
        for line in lines:
            assert "--ignore" not in line, line
            assert "--audit-level" not in line, line
    assert matched, f"frontend job does not run {FRONTEND_AUDIT}"
    text = AUDIT.read_text()
    for marker in IGNORE_MARKERS:
        assert marker not in text


def test_dependency_audit_is_absent_from_ci() -> None:
    ci_text = CI.read_text()
    assert PYTHON_AUDIT not in ci_text
    assert FRONTEND_AUDIT not in ci_text
    assert "python" not in jobs()
    assert "frontend" not in jobs()


def test_milestone_branches_run_ci_and_post_merge() -> None:
    yaml = pytest.importorskip("yaml")
    post_merge = yaml.safe_load(POST_MERGE.read_text())
    for branches in (triggers()["push"]["branches"], post_merge[True]["push"]["branches"]):
        assert "main" in branches
        assert "milestone/**" in branches
    assert "phase/**" in triggers()["push"]["branches"]
    assert "pull_request" in triggers()


def test_this_repository_merges_milestone_branches_without_a_person() -> None:
    config = load_project_config(ROOT)
    assert config.merge_policy == "human"
    assert config.milestone_policy == "auto"
    rules = (ROOT / "AGENTS.md").read_text().split("\n- ")
    assert any("into `main`" in rule and "human approval" in rule for rule in rules)
    assert any(
        "`milestone/**`" in rule and "required checks" in rule and "no human approval" in rule
        for rule in rules
    )
    section = (ROOT / "docs" / "deliver.md").read_text().split("\n### Milestone branches\n")[1]
    section = section.split("\n## ")[0]
    for term in (
        "[land] milestone",
        "base commit",
        "git fetch --no-tags origin refs/heads/<branch>:refs/heads/<branch>",
        "force pushes",
        "deletion",
        "linear history",
    ):
        assert term in section


def test_r2_web_job_has_no_path_filter():
    spec = job("web")
    assert "if" not in spec, "web job has a job-level if"
    on = triggers()
    for key in ("push", "pull_request"):
        assert key in on, f"web job does not run on {key}"
        trigger = on[key] or {}
        assert "paths" not in trigger, f"{key} trigger has paths"
        assert "paths-ignore" not in trigger, f"{key} trigger has paths-ignore"

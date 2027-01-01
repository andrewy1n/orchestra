import os
import re
import stat
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import TypeGuard

import pytest
import yaml

from orchestra.conductor.landing import ci_parity
from orchestra.config.project_config import load_project_config
from orchestra.tuner.evidence.check_signing import sign_result, verify_result

ROOT = Path(__file__).resolve().parents[2]
SECRET = "TUNER_SIGNING_KEY"
LEVELS = [
    ("post-merge", "post-merge", {"test-canon", "test-config", "test-tuner", "semgrep-scan"}),
    (
        "scheduled",
        "schedule",
        {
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
            "semgrep-assertion-baseline",
        },
    ),
    ("scheduled-coverage", "schedule", {"coverage-map"}),
]
NAMES = [name for name, _, _ in LEVELS]
SCHEDULED = ["scheduled", "scheduled-coverage"]
PINNED = re.compile(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}")


def _is_mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, Mapping)


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _mapping(value: object) -> Mapping[object, object]:
    assert _is_mapping(value), value
    return value


def _path(name: str) -> str:
    workflow = "scheduled" if name in SCHEDULED else name
    return f".github/workflows/{workflow}.yml"


def _workflow(name: str) -> Mapping[object, object]:
    path = ROOT / _path(name)
    assert path.is_file(), f"{_path(name)} does not exist"
    loaded: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    return _mapping(loaded)


def _triggers(name: str) -> Mapping[object, object]:
    # YAML 1.1 reads the key `on` as a boolean.
    return _mapping(_workflow(name).get(True))


def _jobs(name: str) -> list[Mapping[object, object]]:
    return [_mapping(job) for job in _mapping(_workflow(name).get("jobs")).values()]


def _job_steps(job: Mapping[object, object]) -> list[Mapping[object, object]]:
    steps = job.get("steps")
    assert _is_list(steps), steps
    return [_mapping(step) for step in steps]


def _job(name: str) -> Mapping[object, object]:
    prefix = f"uv run orchestra levels run --level {name} "
    found = [
        job for job in _jobs(name) if any(_run(step).startswith(prefix) for step in _job_steps(job))
    ]
    assert len(found) == 1, found
    return found[0]


def _steps(name: str) -> list[Mapping[object, object]]:
    return _job_steps(_job(name))


def _run(step: Mapping[object, object]) -> str:
    return str(step.get("run", "")).strip()


def _level_step(name: str) -> int:
    prefix = f"uv run orchestra levels run --level {name} "
    found = [i for i, step in enumerate(_steps(name)) if _run(step).startswith(prefix)]
    assert len(found) == 1, found
    return found[0]


def _key_step(name: str) -> int:
    found = [i for i, step in enumerate(_steps(name)) if f"secrets.{SECRET}" in str(step)]
    assert len(found) == 1, found
    return found[0]


def _flag(name: str, flag: str) -> str:
    line = _run(_steps(name)[_level_step(name)])
    found = re.search(rf'{flag} "\$RUNNER_TEMP/([^"/]+)"', line)
    assert found, f"{flag} is not a quoted path directly under $RUNNER_TEMP: {line}"
    return found[1]


def _write_key(name: str, runner_temp: Path, secret: str) -> subprocess.CompletedProcess[str]:
    step = _steps(name)[_key_step(name)]
    assert _mapping(step.get("env")) == {SECRET: f"${{{{ secrets.{SECRET} }}}}"}
    env = {**os.environ, "RUNNER_TEMP": str(runner_temp), SECRET: secret}
    return subprocess.run(
        ["bash", "-e", "-c", _run(step)],
        cwd=runner_temp,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(("name", "trigger", "checks"), LEVELS)
def test_repo_binds_the_level_to_its_trigger_in_the_engineering_area(
    name: str, trigger: str, checks: set[str]
) -> None:
    levels = load_project_config(ROOT).levels
    assert name in levels
    level = levels[name]
    assert (level.trigger, level.area) == (trigger, "engineering")
    assert set(level.checks) == checks


def test_ci_parity_covers_both_trigger_workflows() -> None:
    assert dict(load_project_config(ROOT).ci.workflows) == {
        trigger: _path(name) for name, trigger, _ in LEVELS
    }
    assert ci_parity.problems(ROOT) == []


def test_post_merge_runs_only_on_a_push_to_main_or_a_milestone_branch() -> None:
    assert _triggers("post-merge") == {"push": {"branches": ["main", "milestone/**"]}}


def test_scheduled_runs_daily_and_on_request() -> None:
    triggers = _triggers("scheduled")
    assert set(triggers) == {"schedule", "workflow_dispatch"}
    schedule = triggers["schedule"]
    assert _is_list(schedule) and len(schedule) == 1, schedule
    cron = str(_mapping(schedule[0])["cron"]).split()
    assert len(cron) == 5 and cron[0].isdigit() and cron[1].isdigit(), cron
    assert cron[2:] == ["*", "*", "*"]


@pytest.mark.parametrize("name", NAMES)
def test_workflow_grants_read_access_to_contents_only(name: str) -> None:
    assert _workflow(name).get("permissions") == {}
    assert all(job.get("permissions") == {"contents": "read"} for job in _jobs(name))


@pytest.mark.parametrize("name", NAMES)
def test_workflow_pins_actions_and_drops_checkout_credentials(name: str) -> None:
    used = [step for step in _steps(name) if "uses" in step]
    assert used
    for step in used:
        assert PINNED.fullmatch(str(step["uses"])), step["uses"]
        if str(step["uses"]).startswith("actions/checkout@"):
            assert _mapping(step.get("with")).get("persist-credentials") is False


@pytest.mark.parametrize("name", NAMES)
def test_level_run_writes_bundle_and_key_outside_the_checkout(name: str) -> None:
    assert _flag(name, "--bundle").endswith(".json")
    assert _flag(name, "--bundle") != _flag(name, "--key")


def test_editable_install_metadata_is_ignored() -> None:
    metadata = "orchestra.egg-info/PKG-INFO"
    ignored = subprocess.run(
        ["git", "check-ignore", "-q", "--", metadata],
        cwd=ROOT,
        check=False,
    )
    assert ignored.returncode == 0, metadata
    tracked = subprocess.run(
        ["git", "ls-files", "--", metadata],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert tracked.stdout == ""


@pytest.mark.parametrize("name", NAMES)
def test_bundle_is_uploaded_even_when_a_check_fails(name: str) -> None:
    after = _steps(name)[_level_step(name) + 1 :]
    uploads = [s for s in after if str(s.get("uses", "")).startswith("actions/upload-artifact@")]
    bundles = [
        step for step in uploads if _mapping(step.get("with")).get("name") == f"tuner-bundle-{name}"
    ]
    assert len(bundles) == 1, uploads
    assert bundles[0].get("if") in ("always()", "${{ !cancelled() }}", "${{ always() }}")
    options = _mapping(bundles[0].get("with"))
    assert options.get("path") == f"${{{{ runner.temp }}}}/{_flag(name, '--bundle')}"


def test_scheduled_levels_run_in_parallel_jobs() -> None:
    jobs = [_job(name) for name in SCHEDULED]
    assert jobs[0] != jobs[1]
    assert len(_jobs("scheduled")) == len(jobs)
    assert all("needs" not in job for job in jobs)


def test_scheduled_coverage_job_uploads_the_coverage_map() -> None:
    uploads = [
        step
        for step in _steps("scheduled-coverage")
        if str(step.get("uses", "")).startswith("actions/upload-artifact@")
        and _mapping(step.get("with")).get("name") == "coverage-map"
    ]
    assert len(uploads) == 1, uploads
    options = _mapping(uploads[0].get("with"))
    assert options.get("path") == "${{ runner.temp }}/coverage-map.json"
    assert options.get("if-no-files-found") == "error"


@pytest.mark.parametrize("name", SCHEDULED)
def test_scheduled_prepares_the_split_suites_before_the_level_run(name: str) -> None:
    before = _steps(name)[: _level_step(name)]
    node = [
        i
        for i, step in enumerate(before)
        if str(step.get("uses")).startswith("actions/setup-node@")
    ]
    frontend = [
        (i, _run(step))
        for i, step in enumerate(before)
        if step.get("working-directory") == "dashboard/frontend"
    ]
    assert len(node) == 1
    assert [command for _, command in frontend] == ["npm ci", "npm run build"]
    assert node[0] < frontend[0][0]
    go = [step for step in before if str(step.get("uses")).startswith("actions/setup-go@")]
    assert len(go) == 1
    assert _mapping(go[0].get("with")).get("go-version") == "1.25"


@pytest.mark.parametrize("name", NAMES)
def test_signing_key_is_written_privately_before_the_level_run(name: str, tmp_path: Path) -> None:
    assert _key_step(name) < _level_step(name)
    source = tmp_path / "source"
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "ci", "-f", str(source)],
        check=True,
    )
    secret = source.read_text(encoding="utf-8").rstrip("\n")
    runner_temp = tmp_path / "runner"
    runner_temp.mkdir()
    done = _write_key(name, runner_temp, secret)
    assert done.returncode == 0, done.stderr
    assert done.stdout == "" and done.stderr == ""
    key = runner_temp / _flag(name, "--key")
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    payload = {"check": "test-canon"}
    signed = {**payload, "signature": sign_result(payload, key)}
    public = source.with_suffix(".pub").read_text(encoding="utf-8")
    signers = f'ci namespaces="tuner-check" {public}'.encode()
    assert verify_result(signed, signers)


@pytest.mark.parametrize("name", NAMES)
def test_missing_secret_is_named_and_the_level_still_runs(name: str, tmp_path: Path) -> None:
    done = _write_key(name, tmp_path, "")
    assert done.returncode == 0, done.stderr
    assert "::error::" in done.stdout
    assert SECRET in done.stdout
    assert not (tmp_path / _flag(name, "--key")).exists()
    assert "if" not in _steps(name)[_level_step(name)]
    assert "continue-on-error" not in _steps(name)[_level_step(name)]


@pytest.mark.parametrize(
    "text",
    [
        "ssh-keygen -t ed25519",
        f"gh secret set {SECRET}",
        ".tuner/allowed_signers",
        'namespaces="tuner-check"',
    ],
)
def test_docs_tell_a_human_how_to_set_up_the_signing_key(text: str) -> None:
    assert text in (ROOT / "docs/verification.md").read_text(encoding="utf-8")

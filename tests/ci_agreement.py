from collections.abc import Mapping

import yaml

from orchestra.conductor.landing.ci_checks import CheckList

SETUP_UV = "astral-sh/setup-uv"

LINT_CONFIG_BASE = """if [ "$GITHUB_EVENT_NAME" = "pull_request" ]; then
  base="$PR_BASE"
  reason="pull request base"
  if [ -z "$base" ]; then
    echo "::error::Pull request base SHA is missing."
    exit 1
  fi
elif [ -n "$PUSH_BASE" ] \\
  && [ "$PUSH_BASE" != "0000000000000000000000000000000000000000" ] \\
  && git cat-file -e "$PUSH_BASE^{commit}" 2>/dev/null \\
  && git merge-base --is-ancestor "$PUSH_BASE" HEAD; then
  base="$PUSH_BASE"
  reason="push before"
else
  if ! base="$(git merge-base origin/main HEAD)"; then
    echo "::error::Cannot find a merge base with origin/main."
    exit 1
  fi
  reason="merge-base with origin/main"
fi
echo "Comparing Python policy against $base ($reason)."
python3 scripts/check_lint_config.py --base "$base\""""

SEMGREP_SUMMARY = """uvx semgrep@1.186.0 scan --metrics=off --disable-version-check --strict --config .semgrep/advisory \\
  --text --output "$RUNNER_TEMP/semgrep-advisory.txt"
{
  printf '### Broad exception review\\n\\n'
  printf 'Review each handler against its failure contract. Findings are advisory.\\n\\n'
  printf '```text\\n'
  cat "$RUNNER_TEMP/semgrep-advisory.txt"
  printf '\\n```\\n'
} >> "$GITHUB_STEP_SUMMARY\""""

CI_ONLY_STEPS: dict[str, str] = {
    "uv sync --locked --group dev": "installs dependencies for a job",
    "npm ci": "installs frontend dependencies for a job",
    "npx playwright install --with-deps chromium": "installs the browser for the end-to-end job",
    "npm run e2e": "browser end-to-end job runs only in CI",
    LINT_CONFIG_BASE: "finds the comparison base for the lint-config check from the CI event",
    SEMGREP_SUMMARY: "advisory semgrep summary reports findings and never fails",
}


def _mapping(value: object, where: str) -> Mapping[object, object]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{where} is not a mapping")
    return value


def _steps(workflow_text: str) -> list[Mapping[object, object]]:
    data = _mapping(yaml.safe_load(workflow_text), "workflow")
    jobs = _mapping(data.get("jobs"), "jobs")
    steps: list[Mapping[object, object]] = []
    for name, job in jobs.items():
        raw = _mapping(job, f"job {name}").get("steps", [])
        if not isinstance(raw, list):
            raise ValueError(f"steps of job {name} is not a list")
        steps.extend(_mapping(step, f"step in job {name}") for step in raw)
    return steps


def problems(workflow_text: str, check_list: CheckList, ci_only: Mapping[str, str]) -> list[str]:
    try:
        steps = _steps(workflow_text)
    except (ValueError, yaml.YAMLError) as error:
        return [f"workflow is unreadable: {error}"]
    commands = {check.command for check in check_list.checks}
    found: list[str] = []
    seen: set[str] = set()
    for step in steps:
        run = step.get("run")
        if run is not None:
            if not isinstance(run, str):
                found.append(f"run is not text: {run!r}")
            else:
                line = run.strip()
                seen.add(line)
                if line not in commands and line not in ci_only:
                    found.append(f"CI runs a line the check list does not name: {line}")
        uses = step.get("uses")
        if isinstance(uses, str) and uses.startswith(SETUP_UV):
            options = step.get("with")
            version = options.get("python-version") if isinstance(options, Mapping) else None
            if str(version) != check_list.python:
                found.append(
                    f"python-version {version} differs from check list python {check_list.python}"
                )
    found.extend(
        f"stale CI_ONLY_STEPS entry matches no run line: {key}"
        for key in ci_only
        if key not in seen
    )
    return found

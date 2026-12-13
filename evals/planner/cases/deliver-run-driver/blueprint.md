## Contract

### Requirements

- **R1:** `orchestra deliver run <phase>` refuses a phase with no active `score:blueprint`. The message names `plan`. The refusal writes no store record.
- **R2:** `deliver run` refuses a phase with no work items or a failing `blueprint check`. The message names each check problem. The refusal writes no store record.
- **R3:** `deliver run` creates the phase worktree from the phase `## Landing` section, or reuses it when it exists.
- **R4:** For each wave, `deliver run` runs one build job per `subagent` task in its write_root, or one batch job for the `inline` tasks of the wave. It lands each task separately with an evidence file that it builds from the job result.
- **R5:** When `task land` refuses a task, `deliver run` runs a fix job with the refusal reasons and lands again, up to `fix_retries` times (default 2). When the retries run out, or `task land` waits for a human, it lands a Draft PR that names the task and the reasons.
- **R6:** When `wave end` reports a conflict, `deliver run` runs a resolve job in the phase worktree and calls `wave resolve`. A refused resolve lands a Draft PR.
- **R7:** After the last wave, `deliver run` starts the `phase-verify` level, waits for it in process, and collects it.
- **R8:** A blocking check failure starts a repair round. A pass or an awaiting-input result goes to the review.
- **R9:** The review job gets the reviewer prompt and the review brief, and only read-only tools. `deliver run` records its output as the `review` check and then reads the gate.
- **R10:** A repair round reads failures from the store, runs one job per lane in parallel in the lane write_root, commits each lane, and ends the round. A tripped circuit breaker lands a Draft PR. Otherwise the loop returns to R7.
- **R11:** An outcome job writes the `## Outcome` section. `deliver run` supersedes the phase record and keeps the other sections.
- **R12:** `deliver run` lands a Ready PR when the gate holds, and a Draft PR with the blocker otherwise. It prints the PR URL. Exit 0 means Ready, 1 means Draft, 2 means a usage, store, config, job or git error. `tests/guards/exit_codes.toml` declares these codes.
- **R13:** A second `deliver run` after an interruption continues from the store and git state. It does not land a task twice, write a second repair-pass for a finished round, or write a second Outcome.
- **R14:** The `claude-cli` runner calls `claude -p --output-format json` through `CliTool`, with the job cwd, the `[deliver]` model and timeout, and a prompt file. It returns the final text, the error flag, total tokens, and cost. The evidence file carries `tokens_total`.
- **R15:** Build, fix, resolve and repair jobs may read, edit and run Bash. Every job denies `Bash(canon *)` and `Bash(orchestra *)`. Review and outcome jobs get no edit or write tool. Every job runs with `ORCHESTRA_JOB=1`, and the orchestra hooks do nothing under it.
- **R16:** `deliver run` prints one progress line per event to stderr, and writes the full log under `<git-common-dir>/orchestra/deliver/<phase>/`.
- **R17:** The `deliver` skill runs `orchestra deliver run` and reports the result. `AGENTS.md` names the parent process as the only store writer. The README describes `deliver run`.

### Proof intent

- R1, R2, R3: `tests/stage/test_deliver_preflight.py` with a temporary store and git repo.
- R4, R5, R6: `tests/stage/test_deliver_build_loop.py` with a fake job runner that writes files, fails on demand, and produces a merge conflict.
- R7, R8, R9, R10: `tests/stage/test_deliver_verify_loop.py` with a fake level runner and a fake job runner.
- R11, R12, R13: `tests/stage/test_deliver_finish.py` with the `none` land adapter, plus a resume case that interrupts the run after each stage.
- R12: the exit-code entries in `tests/guards/exit_codes.toml` and the brief-facts guard.
- R14: `tests/stage/test_claude_cli_runner.py` with a stubbed `claude` executable that records argv and prints fixed JSON.
- R15: the runner argv test, plus a hook test with `ORCHESTRA_JOB=1`.
- R16: the build-loop test reads stderr and the log file.
- R17: the brief-facts guard and the skill text test.

### Non-goals

- Runners for other providers, and the `conductor.agent` plugin group (`agent-runner-adapters`).
- Runner pools, tiers, profiles and quotas (`runner-pools`).
- PR review comments (`deliver-respond`).
- Check caching and task-close test selection (`verify-shift-left`).
- Removing or hiding the plumbing commands (`retire-deliver-steps`).
- Writing a blueprint. `plan` writes it.
- Waiting for PR CI, merging, and `close`.

## Implementation Plan

### Touchpoints

- `orchestra/stage/deliver/__init__.py`
- `orchestra/stage/deliver/runner.py`
- `orchestra/stage/deliver/prompts.py`
- `orchestra/stage/deliver/evidence.py`
- `orchestra/stage/deliver/preflight.py`
- `orchestra/stage/deliver/build_loop.py`
- `orchestra/stage/deliver/verify_loop.py`
- `orchestra/stage/deliver/finish.py`
- `orchestra/stage/deliver/progress.py`
- `orchestra/stage/cli.py`
- `orchestra/stage/hooks.py`
- `orchestra/canon/project_config.py`
- `pyproject.toml`
- `tests/guards/exit_codes.toml`
- `skills/deliver/SKILL.md`
- `orchestra/conductor/briefs/`
- `AGENTS.md`
- `README.md`
- `tests/stage/`

### Local decisions

- The driver lives in `orchestra.stage.deliver`. It needs `views.render_brief`, `views.architecture_context` and the conductor functions. `stage` is the only layer above all of them.
- The driver calls the Python functions behind `wave`, `task land`, `levels`, `repair`, `gate` and `land`. It does not start `orchestra` subprocesses.
- Phase 1 has one runner seam: a `JobRunner` protocol with one `ClaudeCliRunner`. Tests use a fake runner. `agent-runner-adapters` turns the seam into the `conductor.agent` plugin group.
- The repair round reads its failures from the store through `collect_store_failures`. No failures file is written.
- An `inline` wave becomes one batch job. The prompt lists each task with its write_root. The driver lands each task separately.
- `deliver run` treats `task land` exit 3 (waits for a human) as a blocker and lands a Draft PR. It never waits for an approval.
- The config section is `[deliver]` with `model`, `job_timeout_s`, `fix_retries` and `poll_interval_s`. A missing `model` uses the `claude` CLI default.
- Jobs use the user's `claude` login. The runner does not pass `--bare`, because bare mode needs an API key.
- The log goes under the git common dir, so no worktree commits it.

### Risks and open questions

- A build job can edit files outside its write_root. Phase 1 denies the store commands only. `agent-runner-adapters` adds the write_root check.
- A job session in the repo loads the project settings and `CLAUDE.md`. `ORCHESTRA_JOB=1` stops the orchestra hooks, but `CLAUDE.md` still costs tokens on each job.
- `pyproject.toml` and `tests/guards/**` are on the trust surface. The proof packet will list both edits.
- A long run can outlive the terminal. R13 resume covers this. Detached runs are out of scope.

## Architecture Updates

[
  {
    "op": "create",
    "type": "composer:architecture-decision",
    "subject": "deliver-run-driver",
    "payload": {"status": "accepted", "affects": ["orchestra-cli", "conductor"]},
    "body": "## Decision\n\n`orchestra deliver run` in `orchestra.stage.deliver` runs the deliver workflow as code. Agent jobs do build, fix, resolve, repair, review and outcome work only. The driver process is the only store writer.\n\n## Consequences\n\nThe deliver skill is a thin wrapper. `plan` must write the blueprint before `deliver run`."
  }
]

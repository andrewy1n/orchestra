# `orchestra deliver run` — driver loop

## Command

```bash
orchestra deliver run <phase-slug>
```

Exit codes: 0 Ready PR, 1 Draft PR, 2 usage, store, config, job or git error.

## Preconditions

- An active `score:blueprint` for the phase. Otherwise refuse and name `plan`.
- At least one work item, and `orchestra blueprint check` passes.
- The phase body has `## Landing`. The driver creates or reuses the phase worktree.

A refusal writes no store record.

## Loop

```text
preflight                                        (no model)
for each wave:
    wave.start                                   -> tasks, executor, write_roots
    subagent tasks: one build job each, in parallel
    inline tasks:   one batch job for the wave
    for each task: land_and_close(evidence)      evidence built from the job result
        closure 0 -> landed
        closure 1 -> fix job with reasons, land again (max fix_retries, default 2)
        closure 3 -> blocker (waits for a human)
        error     -> stop with exit 2 (what `task land` reports as exit 2)
        any other -> stop with exit 2
    wave.end
        conflict -> resolve job in the phase worktree, git add, wave.resolve
repeat:
    levels phase-verify: start, wait in process, collect
    blocking failure    -> repair round
    pass / awaiting     -> review job, record `review`, gate_terms
        NEEDS_WORK      -> repair round
        PASS            -> break
    repair round: failures from the store (collect_store_failures),
                  start_repair_round, one job per lane in parallel,
                  commit each lane, end_repair_round
                  tripped breaker or lane conflict -> blocker
outcome job -> supersede the phase with ## Outcome
land: Ready, or Draft with the blocker
```

Any blocker skips to the outcome and a Draft land.

## Job roles

| Role | Input | Output | Tools |
|---|---|---|---|
| build | `render_brief` output, write_root | Code change | read, edit, Bash |
| batch build | Each inline task brief with its write_root | Code changes | read, edit, Bash |
| fix | Brief and `task land` reasons | Code change | read, edit, Bash |
| resolve | Conflicted files and both task briefs | Resolved files | read, edit, Bash |
| repair | Lane brief from `start_repair_round` | Code change | read, edit, Bash |
| review | Reviewer prompt and `build_review_brief` | PASS or NEEDS_WORK | read only |
| outcome | Phase body, Outcome shape, diff stat | `## Outcome` text | read only |

Every job: no skill brief, `ORCHESTRA_JOB=1`, `Bash(canon *)` and `Bash(orchestra *)` denied.

## Resume

A second run reads the store and git state and starts at the first unfinished step. It never lands a task twice, writes a second repair-pass for a finished round, or writes a second Outcome.

## Output

- One progress line per event on stderr, for example `wave 2: 3/4 tasks landed`.
- Full log under `<git-common-dir>/orchestra/deliver/<phase>/`.
- The PR URL and Ready or Draft at the end.

## Config

```toml
[deliver]
model = "claude-sonnet-5-5"   # optional; phase 62 replaces this with pools
job_timeout_s = 1800
fix_retries = 2
poll_interval_s = 10
```

## Command groups after the milestone

| Group | Commands | Fate |
|---|---|---|
| Public | `levels start/collect/record`, `gate`, `land`, `blueprint check`, `blueprint-hash`, `close`, `merge-evidence` | Keep |
| Plumbing | `wave start/end/resolve`, `task land`, `repair plan/start/end` | Keep, separate help heading (phase 65) |
| Prompt builders | `brief`, `review-brief`, `repair-brief` | Keep; the driver calls their functions |
| Retire (phase 65) | Deliver step text and exit-code tables in the brief, `levels poll` as the wait, agent-written evidence | Remove after `deliver run` lands phases with no manual step. Confirm `levels poll` callers first. |

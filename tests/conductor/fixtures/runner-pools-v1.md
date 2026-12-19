## Contract

The pinned `runner-selection.md` gives the config keys, routes, filters, policies, faults and flags that these requirements name.

### Requirements

- **R1:** `orchestra.toml` accepts an `[agents]` table with runners, `tier_order`, tiers, sizes, profiles, roles and limits. Config load fails on an unknown key, an unknown adapter, an unknown policy, or a reference to an undefined runner or tier, and names it. With no `[agents]`, `deliver run` uses one runner from `[deliver] adapter` and `model`. With `[agents]`, either of those two keys fails config load.
- **R2:** `deliver run` reads an untracked `orchestra.local.toml` from the primary checkout. It may add or change `[agents]` only. Any other table, or a tracked file, fails config load and is named.
- **R3:** `score:work-item` has the optional fields `profile` and `needs`. The plan brief tells `plan` to set `size`, `profile` and `needs`, and never a runner or a model. The score schema version, the `.canon/schemas` snapshot and the pin are updated.
- **R4:** Before the first wave, `deliver run` stops with exit 2 and writes no record when an open task names an undefined profile, or has `needs` that no runner of its route can meet. The message names the task and the profile or tags.
- **R5:** Every job gets its runner by the pinned steps: route pool, then `needs` and `min_context`, then pause, then quota, then the pool policy (`preference`, `least-used`, `round-robin`, `weighted`). No model call chooses a runner. The adapter and the model of the job come from that runner.
- **R6:** Each job role takes the pinned route. Inline tasks of one wave share a batch job only when their routes are equal.
- **R7:** Each execution report records the runner, the pool, the dropped runners with their step, the policy and each tier move. `jobs.jsonl` records the same for every job. The conductor schema version, the `.canon/schemas` snapshot and the pin are updated.
- **R8:** A job with a runner fault runs again on another runner. A runner pauses after `pause_after_faults` faults in a row and returns after `cooldown_s`. With no runner left, the run waits for the earliest reset when that wait is at most `quota_wait_max_s`. Otherwise it moves up one tier. At the top tier it exits 2. A later run reads the same ledger.
- **R9:** After `task land` refuses a task twice, the next fix job runs one tier up. At the top tier it stays.
- **R10:** `deliver run` takes `--prefer`, `--exclude` and `--runner` with the pinned rules. An unknown runner name fails before any write.
- **R11:** The README describes `[agents]`, `orchestra.local.toml`, the work-item fields, the pick steps, the faults and the flags.

### Proof intent

- R1: config tests for each failure, for the single-runner default, and for the `[deliver]` conflict.
- R2: config tests for a local override, a local runner that a tracked pool names, a local `[checks]` table and a tracked local file.
- R3: a work-item read test, the `canon-schema-snapshots` check and the brief-facts guard.
- R4: deliver preflight tests for a missing profile and a missing tag that assert the exit and an unchanged store.
- R5: selection tests for each filter step and each policy, with a fixed clock and a seeded random source. A deliver test asserts the adapter and model of a job.
- R6: deliver tests for each role, and for a wave whose inline tasks have two routes.
- R7: a `task land` test for the new fields and a deliver test that reads `jobs.jsonl`.
- R8: deliver tests with a fake runner and a fake clock: retry after each fault kind, pause and return, a short wait, a tier move, exit 2 at the top tier, and a second run that honors a pause.
- R9: a deliver test with a task that `task land` refuses twice.
- R10: CLI tests for each flag, an unknown name and the flag conflict.
- R11: the brief-facts guard.

### Non-goals

- Adding `[agents]` or runner pools to the `orchestra.toml` of this repository.
- Quotas that span repositories or machines, and quotas read from a provider.
- Token quotas.
- A live run with `codex` or `cursor`.
- The `triage` job and PR comments (`deliver-respond`). Config only accepts `roles.triage`.
- Runner selection for the `wave` and `task land` commands outside `deliver run`.
- A `t3` adapter.
- A rule that picks the review provider from the build provider. Each job already has its own context.

## Implementation Plan

### Touchpoints

- `orchestra/canon/agent_config.py` (new)
- `orchestra/canon/project_config.py`
- `orchestra/conductor/agents/`
- `orchestra/stage/deliver/`
- `orchestra/stage/cli.py`
- `orchestra/score/schemas/score.json`
- `orchestra/score/planning/work_item.py`
- `orchestra/conductor/schemas/conductor.json`
- `orchestra/conductor/tasks/execution_cost.py`
- `orchestra/conductor/verification/evidence/evidence.py`
- `orchestra/conductor/briefs/sections/blueprint-template.md`
- `.canon/schemas/score.json`
- `.canon/schemas/conductor.json`
- `.canon/config.json`
- `.gitignore`
- `README.md`
- `docs/plugins.md`
- `tests/`

### Local decisions

- Parsing and merging of `[agents]` is in a new `orchestra/canon/agent_config.py`, because `project_config.py` is already large.
- Selection and the ledger are in `orchestra.conductor.agents`. Selection is a pure function of config, route, ledger, clock and random source. Retries, waits and tier moves are in `orchestra.stage.deliver`.
- `[agents]` comes from the phase worktree, as `[deliver]` does. `orchestra.local.toml` comes from the primary checkout, because an untracked file does not reach a phase worktree.
- `AgentResult.runner` holds the runner name from config. It holds the adapter name only for the single-runner default.
- Quota and pause state live in a ledger file, not in the store. They describe this machine, not the product.
- The ledger writes a line when a job starts, so that parallel jobs see each other.
- A retry keeps the partial work of the failed attempt. The driver never reverts a change.
- A repair job has no `needs`, because a repair lane can span tasks with different needs.

### Risks and open questions

- Open: this repository gets no `[agents]` table here. The milestone criterion "two providers build tasks" needs an `orchestra.local.toml` after the merge.
- The installed `orchestra` must include `agent-runner-adapters` before `deliver run` builds this phase.
- The `codex` and `cursor` adapters have not run live. A pool that names them can fail on a real CLI.
- The rate-limit and auth classes come from text patterns. A missed pattern counts as `crash`, which still retries and pauses.
- A repair job can go to a runner that lacks a skill the code needs.
- Two `deliver run` processes can pick the last quota slot of a runner at the same time.
- A job can write `orchestra.local.toml` when git ignores it. The write checks do not see ignored files.
- `retire-deliver-steps` and `deliver-respond` also change the driver and the README.

## Architecture Updates

[
  {
    "op": "create",
    "type": "composer:architecture-decision",
    "subject": "runner-pools",
    "payload": {"status": "accepted", "affects": ["conductor", "orchestra-cli", "canon", "score"]},
    "body": "## Decision\n\nA blueprint states needs, config states supply, and CLI flags override one run. Fixed rules pick the runner of each agent job from tier and profile pools. Quota and pause state live in a per-repository ledger file outside the store.\n\n## Rationale\n\nA model call that picks runners is not repeatable. Quotas belong to a machine and a login, not to a plan.\n\n## Consequences\n\nA plan never names a runner or a model. `orchestra.local.toml` changes runners only, so it cannot weaken checks."
  }
]

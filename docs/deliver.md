# Deliver

## Deliver run

`orchestra deliver run <phase>` builds a planned phase from one command. A
Python loop owns the workflow. Agent CLI jobs do only the build, fix,
resolve, repair, review and outcome work, under your login for that CLI.

It refuses a phase with no active blueprint, no work item, a failing
`blueprint check`, no `## Landing` section or a coverage map that stays stale after a
fetch. A refusal writes no record.

| Exit code | Result |
|---|---|
| 0 | A Ready pull request is waiting for approval, or the phase merged and closed |
| 1 | The run stopped at a blocker, which may be reported in a Draft pull request |
| 2 | Usage, store, config, job or git error, or the phase is not ready |

For runs that outlive a shell or tool timeout, run the driver detached instead:

- `orchestra deliver start <phase>` runs preflight, acquires the per-phase lock,
  and starts a detached worker (`runs/<run-id>/worker.log`), returning at once.
- `orchestra deliver poll <phase> [--wait <seconds>]` returns the run state
  (exit `3` while running, `0` when Ready or merged, `1` when blocked, `2` on error).
  With `--wait`, a crashed worker is started again once and the poll continues
  on the new run. A Draft or cancelled run stays stopped.
  The restart repeats `--refresh-settings` only when that option was in the
  crashed request and the saved settings file is unchanged since that run started.
- `orchestra deliver run <phase> --refresh-settings`,
  `orchestra deliver start <phase> --refresh-settings` and
  `orchestra deliver respond <phase> --refresh-settings` resolve the operational
  settings again. Preflight uses the new values. The run context then replaces
  the saved file. A failed resolution or preflight keeps the previous file.
- `orchestra deliver cancel <phase>` stops an active detached worker.

A second run reads the store and git and continues from the first unfinished
step. A repair round that ends with `contract-contradiction` keeps blocking
later runs. After a human fixes the cause, run
`orchestra deliver resolve <phase>` to record a correction of that repair
pass. The command fails when the phase has no active contradiction. Then run
`deliver run` again so verification starts at the current HEAD.

Progress goes to stderr and `run.log`. The same directory,
`<git-common-dir>/orchestra/deliver/<phase>/`, also holds `run.json` (pid, stage,
status, CLI flags, and any quota wait), `events.jsonl` (structured events),
`jobs.jsonl`, `run-times.jsonl` and `settings.json`. Each finished, blocked or
failed run of the phase appends one JSON line with `started_at` and `ended_at`
in UTC to `run-times.jsonl`. When a run opens after a crashed run, it first
appends the crashed run using its last update as the end time. Each attempt appends a start line before the
runner and an end line after it. The end line has the role, status, runner, model,
tokens, cost, duration, pick, and the bare prompt and transcript filenames.
`checks/<run-id>/` holds `progress.json` and one `<check>.log` for each check run
of the phase. These files stay after the worktree goes away.

The first run context of a phase writes `settings.json` with `job_timeout_s`,
`fix_retries`, `poll_interval_s`, `merge_timeout_s` and the agent settings. Later
`deliver run`, `deliver start`, `deliver respond` and a merged-phase resume reuse
those values after `orchestra.toml`, `~/.canon/config.toml` or
`orchestra.local.toml` change. Those operational values activate at the next
phase boundary. Verification, review, trust, land and sandbox policy still come
from the current revision. An unreadable or invalid saved file refuses the run
and names `--refresh-settings`. A merged-phase resume with no saved file and
without `--refresh-settings` resolves operational settings from the landing
head's project config plus the global and local layers and writes nothing.

`task land` records `runner`, `model`, `tokens_total`, `cost_usd`,
`job_duration_s` and `attempt` on each execution report. A batch job splits its
tokens, cost and duration over its tasks. `attempt` is 1 plus the number of
earlier reports of the task from the same dispatch. The pick is `runner`,
`pool`, `policy`, `dropped` and `tier_moves`.

Without an `[agents]` table, `[deliver] adapter` picks the
`orchestra.conductor.agent` plugin that runs each job. The default is
`claude-cli`. An unknown name fails at config load. A job that stays failed
ends the run with exit 2, and the message names the error kind: `none`,
`rate_limit`, `auth`, `crash` or `output`. The raw CLI output of each attempt goes
next to its prompt.

| Adapter | CLI | Plan, review, outcome and triage jobs | Other jobs | Usage reported |
|---|---|---|---|---|
| `claude-cli` | `claude -p` | No edit tool | Edit tools | Tokens and cost |
| `codex` | `codex exec` | `--sandbox read-only` | `--sandbox workspace-write` | Tokens |
| `cursor` | `cursor-agent -p` | `--mode ask` | `--force` | None |
| `antigravity` | `agy` | No file writes | File writes | Tokens |
| `opencode` | `opencode run` | No edit tool | Edit tools | Tokens and cost |

The model of the runner goes to its adapter. `claude-cli` jobs load no MCP
server. `codex` jobs ignore your Codex user config. They have network access and
can write to your user cache directory. Run `agy login` before a run
with `antigravity`, because a job cannot log in. Name an `antigravity` model as
`agy models` prints it. `antigravity` jobs can load your Antigravity MCP servers
and plugins. `opencode` jobs need OpenCode 2. Each job starts a private
server and approves each permission that your config does not deny. Name an
`opencode` model as `provider/model`.

## Runner pools

An `[agents]` table in `orchestra.toml` replaces `[deliver] adapter` and `model`.
Setting either key beside it fails config load. Machine defaults load from
`~/.canon/config.toml`. Resolution applies built-in defaults, then project
`orchestra.toml`, then the global file, then the primary checkout's untracked
`orchestra.local.toml`, then run overrides. Global and local files may set
`deliver.job_timeout_s`, `deliver.fix_retries`, `deliver.poll_interval_s`,
`land.merge_timeout_s`, `queue.shutdown_timeout_s`, `queue.parallel` and
`[agents]`. The local file may also set
[dashboard merge access](guides/private-dashboard-hosting.md#allow-merge-actions-on-a-delivery-machine).
Machine files cannot set checks, levels, sandbox, builder checks, review or land
policy. Use `orchestra settings describe|validate|preview|apply|reset` to inspect
or edit these settings; see [Settings](cli.md#settings). Operational settings
activate at the next `phase-boundary`, and `queue.shutdown_timeout_s` and
`queue.parallel` activate at the `next-queue-run`. The settings API cannot change
`dashboard.merge_users`.

```toml
[agents]
tier_order = ["light", "heavy"]   # lowest first

[agents.runners.haiku]
adapter = "claude-cli"
model = "claude-haiku-5-5"
tags = ["python"]

[agents.runners.opus]
adapter = "claude-cli"
model = "claude-opus-5-5"
tags = ["python", "frontend"]

[agents.tiers.light]
pool = ["haiku"]
policy = "preference"   # or least-used, round-robin, weighted

[agents.tiers.heavy]
pool = ["opus"]
policy = "preference"

[agents.sizes]
XS = "light"
S = "light"
M = "light"
L = "heavy"
XL = "heavy"

[agents.roles]
repair = "light"
review = "heavy"
```

A runner also takes `context`, `weight` and `quota = { window = "5h", max_jobs = 40 }`.
`[agents.profiles.<name>]` takes a `pool` and a `min_context`.

`[agents] enabled_providers = ["claude-cli", ...]` lists providers that a tier
may select by model. Each name must be a registered `conductor.agent` plugin,
and a duplicate fails config load. An adapter named by an explicit
`[agents.runners.*]` also counts as enabled. Discovery alone creates no runner
and never enables a provider. An explicit runner stays valid when its provider
is not listed. Config load does not run provider commands.

A tier sets exactly one of `pool` or `models`. `models` is a list of
`<provider>:<model>` strings with non-empty parts. Each distinct reference
generates one internal runner named exactly `<provider>:<model>`, with
`adapter` set to the provider. The name is stable across runs and tiers, so
quota and cooldown state stay attached to that model. A selected model needs
no `[agents.runners.*]` table. The provider must be enabled; otherwise config
load fails and names the provider and `agents.enabled_providers`. Optional
`[[agents.models]]` entries supply `provider`, `model`, `tags`, `context`,
`weight` and `quota` for generated runners. Unknown fields, duplicate
provider/model pairs and unknown providers fail.

`[agents.tiers.<tier>.weights]` maps a runner name or `<provider>:<model>` in
that tier's pool to a positive integer. The `weighted` policy uses the tier
weight when it is set and otherwise uses the runner `weight`, which is
`[[agents.models]].weight` for a generated runner. The same model can have
different weights in two tiers. A tier without `weights` uses the runner
weight.

`orchestra settings providers` lists discovered providers and their model
catalogs. See [Settings](cli.md#settings). An unavailable catalog has a reason.
An available catalog with no models is empty. Discovery does not store,
refresh, or write provider credentials, and it does not run a login flow.

A work item picks its route with three fields:

| Field | Effect |
|---|---|
| `size` | `[agents.sizes]` maps it to a tier. No `size` means `M` |
| `profile` | Optional name of a profile. Its `pool` replaces the tier pool |
| `needs` | Optional tags. The runner must have each one |

| Job | Route |
|---|---|
| build, fix, resolve | The `size` (default `M`), `profile` and `needs` of the task |
| batch | One job for each distinct route of the inline tasks in a wave |
| repair, review | `roles.repair`, `roles.review` |
| plan, outcome, triage | The corresponding role tier, else the review tier |

Each job picks its runner in these steps:

1. Start from the profile pool, else the tier pool of the size or role.
2. Drop runners that miss a `needs` tag or are below `min_context`.
3. Drop paused runners.
4. Drop runners at their quota for the current window.
5. Apply the policy of the pool. A profile pool uses `preference`.

| Policy | Picks |
|---|---|
| `preference` | The first runner in pool order |
| `least-used` | The runner with the fewest jobs in the last 24 hours |
| `round-robin` | The next runner after the last pick from the pool |
| `weighted` | A random runner, by the tier `weights` entry when set, else the runner `weight` |

The run refuses a task with an undefined profile. It also refuses a task that no
runner of its route, or of a higher tier, can serve.

Three flags of `deliver run` and `deliver respond` change the pick for one run:

| Flag | Effect |
|---|---|
| `--prefer <runner>` | The runner wins over the policy when its pool has it and it passes the filters. Repeats |
| `--exclude <runner>` | Drops the runner. Repeats |
| `--runner <runner>` | Runs every job on this runner, with no tier move. `needs`, `min_context`, pause and quota still apply |

An unknown runner name, or `--runner` with either other flag, exits 2 and writes
nothing. Without `[agents]`, the runner name is the adapter name.

A job with a `rate_limit`, `auth`, `crash` or `output` fault runs again on another
runner, and keeps the partial work. A job tries each runner once at most. The
`none` error kind is a model failure and gets no retry. A runner pauses after
`pause_after_faults` (default 3) `rate_limit`, `auth` or `crash` faults in a row,
and returns after `cooldown_s` (default 900).

When no runner of a pool is left, the run waits for the earliest quota reset or
pause end, if that wait is at most `quota_wait_max_s` (default 900). Otherwise the
job moves to the next tier of `tier_order`. At the top tier the run exits 2, and a
later run continues. After `task land` refuses a task twice, its next fix job runs
one tier up. A move up leaves the profile pool. Each move and its reason go to the
log, `events.jsonl`, `jobs.jsonl` and the execution report. A quota or pause wait
records `waiting_until` and `waiting_reason` on `run.json` until it ends.

`<git-common-dir>/orchestra/deliver/runners.jsonl` records the start and end of
each job for quotas, pauses and policies. A start line from `deliver run` includes
the phase, role, and task.

Every job runs with `ORCHESTRA_JOB=1`. It turns the orchestra hooks off. It makes
`canon` and `orchestra` refuse each command that writes the store. Read commands
work. A test suite that writes a temporary store clears the variable first.
A job that cannot run a check finishes the change and names the command in its report.
`claude-cli`, `antigravity` and `opencode` also deny `canon` and `orchestra` to the job.

## Check runners

`test-impacted` runs through a check runner configured in `[verification.runners]` and
routed by `[verification.routing]`. Both tables merge from `orchestra.toml` and the
primary checkout's untracked `orchestra.local.toml`, and machine values win. Without
either table the built-in `local` runner is the pool. A pool names one or more runners.
`deliver start` validates the merged runner and routing tables during preflight and
refuses an unknown adapter, an invalid adapter config, an unknown key, an undefined pool
name, a runner named twice in the pool, an invalid policy, an invalid duration, or
`prefer_remote_within` with the policy `preference`. The built-in `github-actions` adapter
runs selected tests on GitHub Actions through `.github/workflows/remote-checks.yml`. It
pushes a temporary branch and commit that become public to repository readers, then
deletes the branch after the run. Reinstall Orchestra after an update because plugin ids
and config shapes come from installed metadata. See
[Check runners](verification.md#check-runners).

## Sandboxing and write checks

By default (`[deliver] sandbox = "required"`), each agent job runs inside an OS
write sandbox with no extra packages to install: Linux Landlock on Linux/WSL2
(kernel 5.13+) and `/usr/bin/sandbox-exec` (Seatbelt) on macOS.

- Edit jobs may write only to their assigned worktree(s), a per-job temporary
  directory, user tool caches (`$XDG_CACHE_HOME`, `$XDG_DATA_HOME/uv`), the
  adapter's CLI state, and any paths listed in `[deliver] sandbox_writable_paths`.
- Read-only jobs (`plan`, `review`, `outcome`, `triage`) get no worktree write access.
- The primary checkout, shared `.git` directory, sibling worktrees, and live
  Canon store stay read-only (`GIT_OPTIONAL_LOCKS=0`), so parallel jobs run
  directly in their own worktrees and your own edits or pulls in the primary
  checkout do not stop the run.
- Preflight refuses to start when `sandbox = "required"` and the host OS lacks a
  supported sandbox or a configured `sandbox_writable_paths` entry does not exist.
  Entries in `sandbox_writable_paths` must be absolute paths (or start with `~`).
- On macOS hosts using Keychain auth for `claude-cli` (no `~/.claude/.credentials.json`
  and no `ANTHROPIC_API_KEY`), sandboxed `claude-cli` jobs fall back to sharing writable
  `~/.claude` and `~/.claude.json`, which can race on `~/.claude.json` under parallel
  Claude jobs. Set `ANTHROPIC_API_KEY` or use file-based credentials for per-job config
  isolation.

The driver also checks after each job that its owned root did not move HEAD or
switch branches, that read-only jobs changed no files, and that no record of the
phase changed.

## Delivery previews

When the trusted base `orchestra.toml` declares `[dev]`, an edit job receives a
parent-issued `ORCHESTRA_DEV_CLIENT` in its prompt and environment. The client
lives in per-job scratch and talks to a job-scoped Unix socket. It accepts only
`up`, `status`, `logs`, `reset` and `down`. The parent binds those operations to
the assigned job and worktree, loads service commands from the trusted base, and
runs preparation and services under the host write sandbox. Writable paths are
the environment `data/` and `tmp/` directories plus ignored worktree build
outputs. Live stores, sibling trees and supervisor metadata stay outside that
set.

Read-only jobs receive no client. The parent accepts a connection only from the
process it launched for that job or one of its descendants, and rejects any
other peer before reading its request. A request that names another environment
or adds argv is rejected. The parent captures each assigned worktree before the
job starts, and later changes to that worktree's git metadata cannot move the
preview elsewhere. `up` and `reset` refuse
to start a preview when the required sandbox is unavailable. Edit jobs that
never start a preview still run. Adapter denials of
`canon` and `orchestra` stay in place, and `ORCHESTRA_JOB=1` still blocks store
writes.

Ending, cancelling or timing out a job releases that job's services,
disposable data and ownership, so a later job or a human session can use the
same worktree. A sibling preview keeps running. Independent checks still run
after cleanup. A crashed owner leaves metadata that the next delivery recovers.
Cleanup failures are reported and do not stop unrelated services.

The dashboard lists those worktrees at `GET /api/environments` and reads
bounded service logs at `GET /api/environments/{id}/logs`. Both reads are
passive: they do not start services, claim ownership, renew idle time or write
Canon. `POST /api/environments/{id}/actions` starts, stops or restarts only a
current human-owned phase runtime. Delivery-owned previews stay observable and
read-only. Environment routes accept only a loopback peer and Host, reject
proxy identity headers, and take service commands from the committed primary
checkout policy. Disposable preview apps leave the control routes disabled.

Set `[deliver] sandbox = "off"` to opt out of OS sandboxing and use the legacy
post-hoc guard instead: parallel jobs run in private temporary clones and the
driver fails the group if any unowned run worktree (including the primary
checkout, except a fast-forward pull of `origin/HEAD`) changes while jobs run.

Run `deliver run` only on a repo where you trust the plan.

```toml
[deliver]
adapter = "claude-cli"        # default
model = "claude-sonnet-5-5"   # optional; default: the CLI default
job_timeout_s = 900
fix_retries = 2
poll_interval_s = 10
sandbox = "required"          # "required" (default) or "off"
sandbox_writable_paths = []   # optional extra writable directories
builder_checks = []           # optional ids of command checks that a builder runs

[land]
merge_timeout_s = 900         # default: deliver.job_timeout_s

[queue]
shutdown_timeout_s = 900      # default: deliver.job_timeout_s
parallel = 1                  # 1 to 4
```

`land.merge_timeout_s` limits merge, sync and post-merge waits.
`queue.shutdown_timeout_s` limits how long the queue waits for running items
after a stop. Those waits inherit the project `deliver.job_timeout_s` and ignore
a machine override of the job timeout unless the wait field itself is set.
`queue.parallel` defaults to 1 and accepts 1 to 4. `queue.shutdown_timeout_s`
and `queue.parallel` activate at the next queue run. `deliver.job_timeout_s`
still limits each agent job and the finish wait. Each timeout field is a
positive integer when present. An unknown key in `[queue]` is a config error.

`job_timeout_s` limits one agent job. A process of the job can wait for a
[verification lane](testing.md#keeping-local-verification-responsive). The
deadline moves by the time that at least one process of the job waits. The total
move is at most one extra `job_timeout_s`. The timeout message names the limit
and the credited wait. The job transcript receives the runner output while the
job runs.

A build job runs the command of each `builder_checks` entry before it finishes. A
fix or repair job does not. List suites that a change to one file can break
anywhere, such as architecture guards. The command must hold no placeholder.
While it works, a build job runs named test files. The driver runs the affected
tests after the job. See the [pytest limit of a job](testing.md#keeping-local-verification-responsive).

## Review and checks

After the last task lands, the review runs first. The blocking `phase-verify`
checks start only when the review passes, so a repair of a review finding does not
waste a suite run. After a failed check, the driver repairs it, runs that check
again, reviews the repair, then runs the other checks at the new head. A phase
needs a passing review and passing checks at the same head.

Review findings and other failures (checks and comments) each get 3 repair rounds. A round that
had both kinds counts for both. The repair job gets the full current review and the history of the
earlier rounds. When a review reply has an invalid format, the driver runs one more review job.

When a repair job changes no code, the driver runs the failed checks once more at
the same head. A second failure stops the repair.

For a review finding, the repair brief asks the job to name the broken rule, fix every instance in
its lane and report the places it checked.

Only the failure of a blocking check enters a repair round. A `surface` or `advise`
failure is reported.

When a repair job reports a blocker, its edits stay uncommitted in the phase worktree.
Delivery opens the Draft pull request from the commits, and the run log names the
worktree. Commit or remove the edits before you start the delivery again.

A review after a passing review reads only the later changes. A finding outside
them becomes a follow-up idea. The review reads the whole phase again after a merge
into the branch or a newer blueprint. A newer blueprint also needs a new review at the
same head.

## Linked repairs

`deliver start` refuses a phase that links a repair it cannot prove. The refusal names each repair
and what it lacks, and it comes before any branch or worktree. Each open linked repair needs a
repro or an approved exception. A repair with the `regression` proof method also needs a
`regression_test`, and the project needs a pytest runner that writes a JUnit report.

At `phase-verify`, after the blocking checks pass and before the review, delivery runs the
regression test of each repair at `base` and at the head. A failed proof enters the fix rounds. The
fix job receives the repair, the test ID, both outcomes and both outputs. The phase gate has
one term, `repair-proof:<slug>`, for each such repair. It holds only for a passing proof of the
current test ID at the reviewed head. See [Repair proof](verification.md#repair-proof).

A repair with another proof method does not enter the gate. Delivery publishes the pull request
as Ready and ends the run as done. Automatic merge, `deliver merge` and the dashboard merge button
each refuse while the repair has no sign-off, and they name the repair. A person runs
`orchestra repair sign-off`, then `orchestra deliver merge`. A sign-off names the published head.
It stays valid when later commits only bring in changes from `base`, by the rule of the review.
A change to a phase file after the sign-off makes it invalid.

After the merge, `close` sets `fixed` on each repair whose proof or sign-off holds for the merged
head. A merged phase without a valid proof closes and leaves the repair open. `close` reports the
reason.

`close` writes `### Measures` inside the phase `## Outcome` in the same store
update that moves the phase to done. The measures are `Estimated lines` from
`## Shape`, `Changed lines` from the merge base to the merged head, `Delivery
time` from `run-times.jsonl` plus any open run at close, and `Repair rounds`
from repair pass records. A value that cannot be read is written as
`not measured: <reason>`, and the close action list names it. A second close
adds nothing.

## Stop events

Deliver records the reason for a BLOCKED event in `fields.reason`.
`environment` and `base-failure` give the event owner `environment`. All other
reasons give the owner `contract`, including `unspecified` for a job blocker
without a recognized kind. A check that also fails at the merge base keeps its
check-run owner `outside-the-diff`.

## Deliver merge

With a merge-evidence adapter configured, deliver waits for required CI on the
published head. It can rerun checks that passed at the same head in
`phase-verify`, then repair a remaining failure and publish the verified head.

In [`ci` mode](verification.md#where-the-full-suite-runs), deliver also reruns a
failed suite of `[verify.test-impacted].full_suite` once for each head. It needs
no local pass. After a second failure, one repair round gets all failed checks.
Its brief names the failed tests from each CI log. When the repair changes no
code, delivery stops with a blocker that names the failed checks. It starts no
other CI run or repair for that head.
Deliver updates the branch from `main` when the pull request conflicts or both
branches changed the same file.

`orchestra deliver merge <phase> --head <sha>` requests squash merge for that
head. An active run reads the request, and an idle phase starts a detached run.
`orchestra deliver merge <phase> --cancel --head <sha>` cancels the request for
that head. A new head
requires fresh approval. A blocked decision prevents merge.

This repository sets `[land] merge = "human"` and `[land] milestone = "auto"`.
Deliver closes a merged phase and reads the `post-merge` workflow for the merge commit.

When a person merges on GitHub, the dashboard server closes the phase. It checks
each registered project every 60 seconds. It leaves a phase with an active deliver
run to that run. A refused close appears once in the server log. Without a running
dashboard, the next agent session closes the phase.

### Milestone branches

`[land] milestone` sets the merge policy for a pull request whose base branch
starts with `milestone/`. It accepts `human` and `auto`. The default is `human`.
Any other value is a config error. It has no effect on another base branch.

With `human`, a milestone base follows the rules of `main`. With `auto`, deliver
merges after the required checks pass and does not wait for a person. The
`trust-surface`, `human-policy` and `ui` reasons do not apply. `ui` applies
only to a change that matches the visual check scope of the base config, when no
visual report for the head exists. A migration or a contract deviation still
needs a human. Every `blocked` reason still blocks.

The base commit of the pull request supplies the policy. Deliver and the
dashboard read `land.merge`, `land.ui`, `land.milestone`, the trust-surface paths
and the `merge_evidence` adapter from `orchestra.toml` at that commit. A phase
cannot loosen the policy in its own pull request. A path in the visual check
scope of the base or of the head is a UI change. When the base has no
`merge_evidence` adapter, deliver leaves the pull request open and writes a
progress event that names the adapter.

Deliver keeps the local `milestone/<slug>` branch equal to `origin`. It runs
`git fetch --no-tags origin refs/heads/<branch>:refs/heads/<branch>` after the
merge and the close, and before it creates a phase branch. This creates the local
branch when only `origin` has it. Deliver never resets or forces the branch. A
local branch with commits that `origin` lacks, a branch checked out in a
worktree, and a branch that `origin` lacks stop the step with the branch name and
the Git error. Before the build, deliver refuses and creates no phase branch.
After the merge, the phase stays closed, the result states the failure, and a new
run continues at this step with no second merge. Deliver does not update `main`.

Set this protection on `milestone/**` in GitHub. Deliver does not change GitHub settings.

- Require the same checks as `main`. A branch with no required check blocks the
  merge with `ci-unreadable`.
- Block force pushes.
- Block deletion.
- Do not require linear history. Updates from `main` enter the milestone branch
  with a merge commit. Deliver squash merges, and the final pull request into
  `main` can use any merge method that `main` allows.

CI runs on a push to `milestone/**` and on a pull request that targets it.

## Deliver respond

`orchestra deliver respond <phase>` handles review comments on the pull request
of a phase. A human runs it.

```bash
orchestra deliver respond <phase> [--only <comment-id>]... [--skip <comment-id>]...
    [--prefer <runner>]... [--exclude <runner>]... [--runner <runner>]
```

`--only` and `--skip` select the new comments. They do not drop a comment that an
earlier run recorded and did not answer. The runner flags are the flags of
[Runner pools](#runner-pools).

The command refuses to start in these cases. A refusal writes no record and posts
nothing.

- A check of `deliver run` fails, or a work item is not done.
- The phase has no open pull request.
- The reviewer list is empty, or `--only` names no comment of a reviewer.
- The phase worktree is not clean, and no repair round is pending.
- The phase branch diverged from the pull request head. The command
  fast-forwards a branch that is only behind.

### Review order

The review first asks if the phase diff is safe to merge, then if it matches the
contract. A `behavior-bug`, `data-loss` or `visual-defect` that names a trigger,
a consequence and locations blocks at every severity except `minor`, also when
the reviewer marks it advisory. On a repeat review, a late finding outside the
repair still becomes a follow-up idea. When the contract asks for or allows the
defect, the reviewer reports a blocking `judgment` and the delivery waits for a
human decision.

### Repository review rules

Set `[review] rules` to a TOML file inside the phase worktree. Each
`[[rule]]` entry supplies a unique one-line `name` and a one-line
`description`. First and repeat review briefs list these rules. A reviewer
can block with the exact rule name in `requirement`, a trigger, a consequence,
and locations. This repository lists its rules in
[docs/review-rules.toml](review-rules.toml) and includes that file in
`[verification.trust_surface].paths`.

### Visual review

Set `[review.visual]` to give the review the rendered screens of a UI phase.

```toml
[review.visual]
check = "frontend-capture"
output_dir = ".suite/capture"
runner_tag = "vision"
dashboard_url = "http://localhost:8765"
```

| Key | Required | Meaning |
|---|---|---|
| `check` | yes | The id of a command check that renders the screens. Its `scope` decides which phases get a visual review. |
| `output_dir` | yes | A relative directory in the phase worktree. It must not overlap `.suite/capture-base` or `.suite/capture-head`. The check writes `manifest.json`, the PNG screens and `walkthrough.webm` there. |
| `runner_tag` | no | A runner tag. A visual review runs only on a runner that has this tag. |
| `dashboard_url` | yes | The HTTP or HTTPS base URL of the dashboard, with no query or fragment. The visual report link uses it. |

Set `[base_capture] setup` to a shell command that prepares the merge-base
checkout before capture. The command runs in the phase worktree with
`ORCHESTRA_BASE_CHECKOUT` set to the path of that checkout.

A phase gets a visual review when its diff touches a path in the `scope` of
`check`. The diff starts at the merge base, so a change that only the base branch
has does not count. Other phases get no visual section and need no `visual:` line.

The capture writes each screen at 390 and 1280 pixels wide. Orchestra pairs
each after image with the image from the merge base. The review gets the images
whose pixels changed, the new images, and the before images of removed screens.
The report shows every screen at both widths, with changed screens first,
then removed screens, then unchanged screens. Orchestra runs the check once at the merge
base in a detached worktree, after preparing locked frontend dependencies when
the capture needs them, and keeps the
result under the delivery log directory by merge-base SHA. When that capture
fails, the screens have no before image and Orchestra names no removed screens.
The brief states the reason.

The first and the repeat review briefs then hold a `## Visual evidence`
section. It lists the path of each changed or new after image and its before
image. It lists each removed screen with its before image. Orchestra copies
all listed before images to `.suite/capture-base/` and the
after images to `.suite/capture-head/` in the phase worktree. The review job
reads these copies, and the recorded pass covers them. The review job reads
images, not the video.

Before the review, and before it reuses a recorded pass, Orchestra reads
`output_dir` at the phase head. A recorded pass covers only the images that
the reviewer got, including the before images of removed screens. When the
evidence differs, Orchestra runs the review again. When the
output is absent, or its manifest names another revision, Orchestra runs `check`
once through the phase-verify level run and reads the output again. When it is
still unusable, the delivery stops with an error and no review passes.

A review of listed screens must carry an `integration.visual` line that names
each listed screen by its image file name, including removed screens. For
each removed image, the line says whether the removal is intended and why.
The reviewer records that judgment in the visual line. A removal is not a
finding and does not block delivery. A review that omits a listed screen is
invalid. The review job must open each listed after and before image with
the Read tool or Codex `view_image`. A path counts as opened when the job
result lists it in `opened_paths` as an absolute path or relative to the phase
worktree, and both resolve to the same file. Codex credits a viewed image only
when a tool output returned that image, or a resized copy of it, to the model.
A shell read does not count. Missing image opens and visual lines containing
`did not open` or `not opened` invalidate the review. Continuing delivery
with a cached pass from before this check requires a fresh visual review.
When no screen changed and none was removed, the line says so.
Without `runner_tag`, any runner can take the review. With it, a pool in which
no runner has the tag stops the review with an error that names the tag. Tag a
runner only after it has read one image successfully. With no `[agents]` table,
the single configured runner is the pool.

`orchestra levels record` refuses a review of a phase that needs a visual
review, because the command has no visual evidence. Use `orchestra deliver`.

The review job does not start the fixture server or Playwright. Orchestra runs
the capture check before the review, and the other `phase-verify` checks after it.

### Tour review

Set `[review.tour]` to give a UI phase a Playwright tour before review. It
requires `[review.visual]`, because the tour uses the same scope and `runner_tag`.

```toml
[review.tour]
command = 'npm run tour'
guide = "dashboard/frontend/e2e/tour/guide.md"
cwd = "dashboard/frontend"
timeout = 900
```

| Key | Required | Meaning |
|---|---|---|
| `command` | yes | The shell command that runs the retained tour script. Orchestra sets `ORCHESTRA_TOUR_SCRIPT`, `ORCHESTRA_TOUR_TREE`, `ORCHESTRA_TOUR_REVISION` and `ORCHESTRA_TOUR_OUT`. |
| `guide` | yes | A relative path to the guide given to the `tour` job. |
| `cwd` | no | A relative directory where the command runs. |
| `timeout` | no | Seconds for each tour run. The default is 900. |

Version 3 of the blueprint template adds `### Demonstrations` under
`## Contract`. With `[review.tour]` and a touchpoint in the scope of
`review.visual.check`, the section holds UI scenarios or `none: <reason>`. UI
scenarios need `[review.tour]`. Without the table, or outside the scope, plain
`none` passes. Version 1 and version 2 blueprints keep their rules.

When the active blueprint declares UI scenarios, deliver runs the tour before a
review at a new phase head. The script lives at `.suite/tour/script.ts` in the
phase worktree. When no script exists or the scenarios changed, a `tour` job
writes it. The job has edit tools, no allowed paths, and the route of `tour` with
the `review.visual.runner_tag` tag. Git-ignored files are allowed, so a script
under `.suite/` passes and any other change raises `UnsafeJob`. The command
runs in the driver process at HEAD and at the merge base. A `TourEvidenceError`
goes back to the job with the error and the failure screenshot for
`deliver.fix_retries` more attempts. The job corrects the script or ends its
reply with ``UI-DEFECT `<id>`: <text>``. A reported defect ends the attempts for
that scenario and stays in the brief; a later phase head clears reported defects
and runs the script again. When a script error remains after the last attempt and
no defect is reported, the delivery stops with an error that names the scenario.
UI scenarios without `[review.tour]` stop the delivery.

The brief holds `## Phase tour` with the script path, each scenario sentence,
its before and after images, any merge-base error, and any reported UI defect.
The reviewer opens every image and writes one `integration.tour` line that names
each scenario. A review that omits a scenario, does not open an image, or passes
with a reported UI defect is invalid. A reported UI defect needs a blocking
finding and a late finding for it stays blocking instead of becoming a follow-up.
A pass records the tour digest, and a later tour with another digest makes the
review run again. A Ready landing checks that digest at the reviewed revision. A
missing or different digest lands a Draft with the reason.

### Visual report

The visual report gives a person the same screens as the review, including a
Removed screens section with the before images. It is one HTML
file that embeds the images as WebP data and the walkthrough as WebM data.
Orchestra publishes it as a planning artifact whose title holds the full
revision of the phase head. A phase outside the `scope` of `check` has no report.
A Ready landing publishes the report or stops. It stops when the screens differ
from the screens that the passing review covered, or when no delivery recorded
those screens. The error names the `orchestra deliver start` command. A Draft landing publishes it when
the capture names the phase head. Lookup by phase and revision returns the matching
report, including an earlier revision of the same phase. The pull request body
gets a section that links to the exact report revision at `dashboard_url`. The section also names the revision ID, so
`orchestra artifact export --id <revision-id> --output report.html` returns the
exact bytes. The artifact page policy allows `media-src data:` and no network
source. A screen with no before image states that in the report.

### Reviewers

```toml
[review.external]
reviewers = ["your-github-login"]
```

The command reads this list from `orchestra.toml` at the Landing base, not from
the phase branch. Logins match without regard to case.

The command reads line comments, conversation comments and review bodies from
these logins only. It skips pending reviews, empty review bodies and its own
replies. Add the login of each review bot that you trust.

### Classes

A comment that starts with `/fix` or `/decline` gets that class. Otherwise, a
comment in a thread with two handled comments gets `escalate`. A `triage` job
sorts all other comments against the blueprint.

| Class | Rule | Action |
|---|---|---|
| `fix` | A defect, and the fix stays within the blueprint and task scope | Repair, then reply with the commit |
| `decline` | Contradicts the blueprint, is out of scope, or asks for no change | Reply with the reason |
| `escalate` | The fix would change the contract | Change no code, make the pull request a Draft and ask for a decision |

A thread is a line comment with its replies. Each conversation comment and each
review body is its own thread. An edit of a comment body makes the comment new.

A `fix` comment becomes `escalate` when the repair job changes nothing or reports
`BLOCKED`, when the repair-round limit or breaker stops the repair, or when the
phase has a contract contradiction since its blueprint.

### Results

All `fix` comments go to one repair round. A new head gets a review
and `phase-verify` before the pull request can be Ready. The command pushes before it
replies. The proof packet and the pull request body list each comment with its
class and its commit or reason.

| Exit code | Result |
|---|---|
| 0 | The pull request is Ready |
| 1 | The pull request is a Draft |
| 2 | Usage, store, config, job, `gh` or git error, or the phase is not ready |

A second run reads the store, git and the pull request. It continues the
unfinished work and posts no reply twice.

### Clear an escalation

An open escalation keeps the pull request a Draft. It also blocks the gate of a
later `deliver run` of the phase.

1. Start a comment with `/fix` or `/decline`:
   - For a line comment, reply in its thread.
   - For a conversation comment or a review body, edit that comment. A new
     comment is a different thread and does not clear the escalation.
2. Run `orchestra deliver respond <phase>` again.

After a contract contradiction, `/fix` escalates again until
`orchestra deliver resolve <phase>` records that a human resolved it.
`/decline` retracts the escalation, and the pull request stays a Draft until
the blueprint changes or the contradiction is resolved.

## Deliver milestone

Run `orchestra deliver milestone <slug>` to start a detached worker. The command prints the run ID.
Use `--foreground` to run in the calling process. Use `--poll` to read the latest result.
Add `--wait <seconds>` to wait and restart a crashed worker. Use `--cancel` to stop the worker group.
`--parallel <n>` accepts 1 to 4 active phases and cannot be used with `--poll` or
`--cancel`. Without it the run uses `queue.parallel`. The detached worker keeps
the limit in `request.json` and uses it again after a restart. A request without
the value means 1. `--foreground` uses the same limit.

The loop creates `milestone/<slug>` from `origin/main` when needed.
With a limit of 1 it syncs, plans and delivers phases one at a time in ordinal
order. With a higher limit it starts each ready phase while a place is free.
A phase is ready when each phase in its `## Requires` is done and, for a phase
of this milestone, closed on the milestone branch. Phases with progress start
first, then the others, each group in ordinal order. Before planning, overlapping
files from the blueprint or `## Shape` make a ready phase wait without a place.
After planning, phases take ordered claims on their planned files and release
them when they close or stop. A phase stops with `plan-refused` when no phase
is active, no phase stopped and no open phase can become ready.

The loop sets the Landing base before planning.
A phase with plans or work on another base stops with `base-mismatch`.
A resume reads the current records, Git refs and pull requests.
It reuses written plans and resumes incomplete delivery or close steps.
A phase that merges changes a file that another active phase also changed makes
that phase merge the new base and verify again at the new head. Phases merge,
close and wait for their post-merge workflow one at a time.
When no phase of the milestone is active, the run syncs from `main` before a
phase without progress starts. With an active phase it skips that sync.
Two step failures or three worker crashes stop the run.

A phase stop does not stop independent phases, and a phase that requires the
stopped phase does not start. Store locks, no runner, an open post-merge finding
and the same environment failure in two phases of the run stop the whole run.
After a shared cause, active phases end at their next step, sleep or claim wait,
and the run waits at most `queue.shutdown_timeout_s` for them. After a stop time,
no phase without progress starts and active phases finish. The result names the
shared cause, else the first phase stop, else `stop-time`. Cancellation writes a
`cancelled` result, waits at most 30 seconds for phase threads, and ends the
worker process and its jobs. A SIGTERM stops the scheduler, waits at most 30
seconds, and then writes the result.

Each stop names a reason and phase.
Planning stops give `plan-refused` or `plan-<reason>`.
Sync stops give `sync-conflict`, `sync-failed` or `sync-stale`.
Delivery stops give `phase-failed`, `migration`, `contract-deviation` or `needs-human`.
An open post-merge finding gives `post-merge-failed`.
Store locks and exhausted retries give `store-failure` and `crash-limit`.
A repeated environment failure gives `environment-failure`.

The milestone directory records `schedule.jsonl`: one line when a phase becomes
active and one when it ends, with the time, phase, limit, number of active
phases and, at the end, `file_wait_s`. The wait is the time the phase waited only
for files before planning and at its claim. `result.json` carries `parallel`,
`peak_active`, `longest_chain`, `file_waits` and `stops`. A log line that cannot
be parsed raises an error that names the path. A logged run with a limit above 1
adds a `## Schedule` section to the final pull request body with the chain, the
peak and the file wait of each phase from the whole log.

After the phases close and post-merge checks clear, the loop opens or updates one Ready pull request to `main`.
Its body lists phase pull requests and merge commits, trust-surface changes, UI changes, deviations and exit criteria.

| Exit code | Result |
|---|---|
| 0 | A worker started or a Ready pull request is open |
| 1 | The run stopped with a blocker |
| 2 | Usage, store, Git, crash or cancellation |
| 3 | The worker is still running |

## Deliver queue

Use `orchestra deliver queue add <milestone>` to append an aligned milestone.
Use `add --phase <phase>` for an aligned standalone phase. The phase must
target a base outside `milestone/`. Use `--position <n>` to insert at a
one-based position. `list` shows the status and result of each item in order.
`remove <slug>` removes a milestone. Use `remove --phase <slug>` for a
standalone phase, or `remove --finished` to clear completed and stopped items.

Start the worker with `orchestra deliver queue start --until 06:00`. The
time can be the next local occurrence of `HH:MM` or an ISO 8601 time with an
offset. Start accepts the same runner flags as `deliver milestone`.
The default is `queue.parallel`, which is 1 unless a project, global or local
file sets it. `--parallel <n>` accepts 1 to 4 for that start. The limit counts
active phases across all items: each active phase of each milestone and each
standalone phase takes one place from its planning step to its close or stop.
A milestone without a free place waits and continues when any item frees a
place. In a queue run the file claims cover all items, so phases whose planned
file patterns overlap wait for one another in claim order. A limit of 1 keeps
the serial item path. The worker finishes work already in progress
and checks the deadline before starting the next item or a new phase,
including after a phase waits for a file claim. A standalone item ends at
a Ready pull request. The milestone ends at its Ready pull request to main.

Use `orchestra deliver queue poll` to check the worker and restart it after a
crash. Add `--wait [SECONDS]` to wait for the result. Poll exits 0 for
completion or the deadline, 1 for a shared blocker, 2 for an error or
cancellation, and 3 while the worker runs. `orchestra deliver queue cancel`
signals the worker and returns interrupted items to pending.

The queue continues after item failures. Store failures, unavailable runners,
open post-merge findings, and a repeated environment failure stop the run.
Poll returns the paths to the Markdown and JSON morning reports. The report
calls the configured value the limit on active phases and keeps peak overlap as
a measure of items. Remove and add an item again to retry a stopped item.

For the overnight run, start with `--parallel 2` and the desired stop time.
After the worker exits, use the paths from `poll` to open `report.md` or
`report.json` and the adjacent `result.json`. Record the run ID, configured
limit on active phases, measured peak overlap, item outcomes, and final stop
reason from those files in the phase outcome for exit criterion 4.

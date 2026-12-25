# orchestra

One product for a software-engineering loop run by agents:
classify the ask, plan only the focused effort, build independent
tasks with parallel subagents, verify with checks and an independent review.
Install this repo as a plugin. It is not a template you copy into
other projects.

[Concepts](CONCEPTS.md) explains how Orchestra organizes work and what its status
terms mean.

## Components

See [Architecture](ARCHITECTURE.md) for the module map and phase walkthrough, and
[Design](DESIGN.md) for the reasoning behind the structure.

| Package | Namespace | Role |
|---|---|---|
| `orchestra` | — | CLI entry point, views, sessions, and metrics |
| `orchestra.canon` | — | Record store and the `canon` CLI |
| `orchestra.composer` | `composer` | Product areas, ideas, and placements |
| `orchestra.score` | `score` | Work planning record types |
| `orchestra.conductor` | `conductor` | Dispatch: gate, land, repair, levels, reviewer |
| `orchestra.tuner` | `tuner` | Evidence: verdict, claims, audit, binding (`orchestra verify`) |
| `orchestra.stage` | — | Session hooks and the install bridge |
| `orchestra.tools` | — | `CliTool` and Git client |

The [registered schema modules](pyproject.toml) define record types and lifecycles.
Canon validates each store against the snapshots in its `.canon/schemas/`.

The plan is a derived view over records. Only the **focused effort**
is written; for delivery-shaped work, only the **current phase** gets a
`blueprint` and `work-item` records.

## Quick start

1. Install **canon** and the **orchestra** plugin (see Install).
2. Install [uv](https://docs.astral.sh/uv/getting-started/installation/). It runs the web dashboard.
3. In your project, run the `init` skill once. It runs `canon init --schemas score,conductor,tuner` and creates the store the dashboard reads.
4. Run `dashboard/bin/web` from inside your repo to open the web dashboard.

Write and register third-party plugins with the [plugin author guide](docs/plugins.md).

## Kinds

`kind` is data on the goal and each work-item, not a new skill:

| Kind | Use |
|---|---|
| `deliver` | Specified change; done is a binary check |
| `repair` | Something is wrong; diagnose, then fix |
| `evaluate` | The work is a campaign or comparison |
| `incidental` | One-off; no records if it fits this chat |

Focus is a subject string (which effort this chat is on). An effort
is a product area; new work in it is a new phase. Optional
`score:milestone` records group phases under a time-bounded
outcome; focus stays the effort. Other live goals stay live; a
finished effort closes with `status: closed`. A merged effort lists
the old slugs in `merged_from`.
Handoff groups by `effort`. See [Kinds and focus](orchestra/conductor/briefs/sections/kinds-and-focus.md).

## Install

The installer installs the orchestra and canon commands when they are missing.

```bash
uvx --from git+https://github.com/andrewy1n/orchestra orchestra install
```

Without uv, run the bootstrap script:

```bash
curl -fsSL https://raw.githubusercontent.com/andrewy1n/orchestra/main/install.sh | sh
```

### Claude Code

Install canon (above), then add the orchestra marketplace and plugin:

```bash
claude plugin marketplace add andrewy1n/orchestra
claude plugin install orchestra@orchestra -y
```

Install id is `orchestra@orchestra`. If a marketplace with that name
already points elsewhere: `claude plugin marketplace remove orchestra`
then add again.

### Cursor

Install canon with `uv tool install` (above). From a checkout, install the
Cursor host:

```bash
git clone https://github.com/andrewy1n/orchestra.git
./bin/orchestra install --only cursor
```

Then reload Cursor. Or install from the repository URL in the Cursor plugin
flow.

#### Codex / other Agent Skills hosts

Use the installer's skills profile when one exists: `npx skills add -a codex`
(or `-a gemini-cli`, `-a github-copilot`, `-a cline`, `-a windsurf`), as listed
under [Install with the CLI](#install-with-the-cli). The installer runs that
tail for a `kind: skills` row and records the profile in the registration.

To install by hand, copy or symlink each generated skill directory into the
host's skills directory: `align`, `plan`, `deliver`, `close`, `init`,
`triage-ideas`, and `analyze-sessions`. Every directory is
self-contained. Each skill gets the shared rules at run time from
`orchestra workflow brief`, so install orchestra and canon with
`uv tool install` (above) so both are on PATH.

## Install with the CLI

The installer writes one host payload per provider. Native hosts get
`skills/` and their host-shaped files; `kind: skills` hosts
delegate to `npx skills add`. It is idempotent: one registration per host
per install scope, and a second run changes nothing.

With no host flags on an interactive terminal, `install` opens a
host-selection wizard. It lists every provider with project and global
detection, defaults to the detected hosts, and asks for scope and mode
before printing the plan and asking for confirmation. In a script or CI
run it selects the detected hosts instead. If no host is detected, it
exits 2 and asks for `--all`, `--only`, or `--interactive`.

### CLI install

Put the `orchestra` console script on PATH:

```bash
uv tool install "git+https://github.com/andrewy1n/orchestra.git@<ref>"
```

Replace `<ref>` with a branch, tag, or commit. The console script serves the
subcommands listed under [CLI](#cli). Host installs run from a checkout as
`./bin/orchestra install`, because the installer reads `skills/`,
`agents/`, and `hosts/` from that tree.

### From a checkout

Developers install the checkout in place:

```bash
uv tool install --editable ~/orchestra
```

### Host matrix

This table matches `installer/providers.json`. `Provider id` is the `--only`
value. A native host installs at the project root by default and at the
global root with `--global` or `--scope global`. A `kind: skills` host
delegates to the `npx skills add` profile in the last column; native hosts
have no profile. Run `./bin/orchestra install --list` to print the same
matrix with current project and global detection.

| Host | Provider id | Kind | Project root | Global root | Skills profile |
|---|---|---|---|---|---|
| Claude Code | `claude` | native | `.claude` | `.claude` | — |
| Cursor | `cursor` | native | `.cursor` | `.cursor` | — |
| OpenCode | `opencode` | native | `.opencode` | `.config/opencode` | — |
| Codex | `codex` | skills | `.codex` | `.codex` | `codex` |
| Gemini CLI | `gemini` | skills | `.gemini` | `.gemini` | `gemini-cli` |
| GitHub Copilot | `copilot` | skills | `.github` | `.copilot` | `github-copilot` |
| Cline | `cline` | skills | `.cline` | `.cline` | `cline` |
| Windsurf | `windsurf` | skills | `.windsurf` | `.codeium/windsurf` | `windsurf` |

### Hooks

Native hosts get optional session and edit hooks when their payload declares
them. Claude merges `SessionStart`, `PostToolUse`, and `Stop` hooks into
`.claude/settings.json` (or `~/.claude/settings.json` with `--global`), which
is where Claude reads project and user hooks. Cursor writes
`.cursor/hooks.json`, and OpenCode writes `plugins/plugin.js` under its root
(`.opencode/plugins/plugin.js` for a project install,
`~/.config/opencode/plugins/plugin.js` with `--global`). The OpenCode plugin
runs only the edit hook, so OpenCode sessions get no start or stop hook.
`orchestra hook-start` injects the handoff, and `orchestra hook-stop`
validates the store and blocks only on new errors. `hook-start` also starts a
resident server that keeps the validation modules imported. `hook-stop` sends
its input to that server, which takes about 0.06 s instead of about 0.1 s for a fresh
process. The server runs per user, per code version, and per baseline directory,
and it exits after an hour without a stop hook. If the server cannot start or
answer, the stop hook blocks and says why. It never falls back to a slow
in-process run. Set `ORCHESTRA_HOOK_SERVER=off` to run `hook-stop` in the
hook process. After a file edit,
`orchestra hook-edit` runs the edit checks and returns failures to the agent.
It never blocks the edit. Claude and OpenCode stop waiting for it after 120
seconds, so keep edit level budgets below that. A host payload that omits
hooks still installs cleanly: the skills call `orchestra handoff`
themselves when the handoff was not injected.

### Detect and choose

`--list` prints every provider with its project and global detection status
and writes nothing:

```bash
./bin/orchestra install --list
```

`install` with no host flags on a TTY launches the host-selection wizard. It
accepts provider numbers, ids, ranges, comma- or space-separated values,
`all`, or `quit`; a blank answer selects the detected hosts. It then asks
for project or global scope (default project) and symlink or copy mode
(default symlink), prints the full plan, and asks before writing.
`--interactive` forces the wizard without a TTY, and
`--non-interactive`/`--yes` suppresses prompts. With no host flags and no
TTY, the installer uses detected hosts; if none are detected it exits 2
with guidance and writes nothing.

```bash
./bin/orchestra install --interactive
./bin/orchestra install --yes --only claude
```

### Dry run first

Run a dry run before touching a host. It prints the plan and writes nothing:

```bash
./bin/orchestra install --all --dry-run
```

Then install one host, or every host with `--all`:

```bash
./bin/orchestra install --only claude
./bin/orchestra install --only cursor
./bin/orchestra install --only opencode
./bin/orchestra install --only codex
./bin/orchestra install --only gemini
./bin/orchestra install --only copilot
./bin/orchestra install --only cline
./bin/orchestra install --only windsurf
```

A `kind: skills` row runs its `npx skills add` tail instead. The installer
passes the checkout as the source, selects every skill, and adds `-g` for
`--global`:

```bash
npx skills add -a codex
npx skills add -a gemini-cli
npx skills add -a github-copilot
npx skills add -a cline
npx skills add -a windsurf
```

Each profile also gets `<checkout> -s '*' -y` after `add`.

`npx skills add` copies skills into `.agents/skills` under the install base.
In symlink mode (the default from a checkout) the installer then replaces each
copy it finds there with a symlink to `skills/<name>`. `--copy` keeps the
copies.

The installer checks `.agents/skills` and the host's own skills directory, such as
`~/.codeium/windsurf/skills`. It exits with an error that names any skill the
delegate did not install.

A missing or failing `npx` stops installation for that provider. After successful
delegation, the registration records the profile. `--uninstall` removes the
registration and leaves the profile managed by `npx skills`. To install the
allowlisted payload directly, select `kind: directory` in the provider matrix.

### Scope and flags

| Flag | Effect |
|---|---|
| `--only <id>` | Install one provider; repeat for more. Default is the detected hosts. |
| `--all` | Select every provider in the matrix. |
| `--list` | Print the matrix with project/global detection and write nothing. |
| `--scope <scope>` | Install into `project` (default) or `global` user directories. |
| `--global` | Alias for `--scope global`; cannot be combined with `--scope`. |
| `--interactive` | Force the wizard even when standard input is not a TTY. |
| `--non-interactive`, `--yes` | Never prompt; use explicit flags or detected hosts. |
| `--dry-run` | Print the plan and write nothing. |
| `--copy` | Copy the payload instead of symlinking to the checkout. |
| `--uninstall` | Remove exactly what the adapter registered. |
| `--home <dir>` | Redirect the whole install under DIR (tests, throwaway homes). |

The default is a project install with symlinks, so keep the checkout. Use
`--copy` for a standalone snapshot, `--scope global` or `--global` for the
user directories in the matrix, and `--uninstall` to remove what the
registration recorded:

```bash
./bin/orchestra install --only claude --copy
./bin/orchestra install --only claude --global
./bin/orchestra install --only claude --uninstall
```

## Use

In whatever repo you are building:

| Skill | When |
|---|---|
| `align` | Optional conversation; on go, write milestones and thin phase outlines |
| `plan` | Write the blueprint and the initial work items, check them, and stop for review |
| `deliver` | Run `orchestra deliver run` and report the Ready or Draft pull request |
| `close` | After the pull request merges, close the phase from the primary checkout |
| `init` | First time on a repo, or a new effort subject |
| `triage-ideas` | Assign a product area, create an area, or dismiss open ideas with no area |
| `analyze-sessions` | Propose workflow fixes from past session metrics |

Managed upgrades remove the old `settle-phase`, `plan-phase`,
`execute-phase`, and `verify-work` entry points, and the retired
`engage`, `spec`, `design`, `tasks`, `execute`, `verify`, `land`, and
`run` skills. They add no aliases.

On first use, `init`, `align`, `plan`, or `deliver` runs
`canon init --schemas score,conductor,tuner` in that repo. The store is marked
by `.canon/config.json`. Skills stay in the plugin. After a tool
upgrade, run `canon schemas sync`.

`init` writes the effort and a `score:phase` record for every phase
it can currently name (all `planned`) — not work-items. `align` writes
milestones and thin phase outlines when the user says go. `plan`
writes the blueprint and the initial work-items for review. `deliver`
builds from them with [`orchestra deliver run`](#deliver-run), which adds
the phase `## Outcome` and lands the phase branch. Running `deliver`
approves the plan. `close` runs after the pull request merges. It
refuses an open phase with a missing or invalid `## Outcome`, and it reports the
milestone's later phases and, after the last one, each Exit criterion
as met or unmet.

A milestone phase has `## Requires` and `## Provides`. Use a backticked earlier
phase slug, a colon, and the exact Provides entry for each dependency. Use
`none` for an empty section and run `orchestra plan check-outline <phase-slug>`
after writing it. Earlier phases are done or live in the same effort with a
lower ordinal.

Outcomes have Landed, Deviations, Provides, Deferred, and Met exit criteria.
Tag deviations with `[plan]`, `[code]`, `[env]`, or `[scope]`. Repeat each
Provides entry word for word with `- confirmed: <entry>` or
`- broken: <entry>`. Close reports the marks, including broken ones. The plan
view reports the share of tagged deviations attributed to the plan and how
many entries it excluded.

Task state is the work-item's lifecycle (`planned -> in_progress ->
done`, plus `withdrawn`/`superseded`), not a payload flag. Dependencies
are `depends_on` edges between work-items; readiness and wave are
derived by the engine at read time (`derived.ready`, `derived.wave`) —
nothing writes them.

Dispatch derives each wave's executor from task size, estimates, and project
settings. Write `executor` only for an explicit `inline` or
`subagent` override. Every task in a wave uses the same executor.

The phase body includes a `## Landing` section with branch
`phase/<phase-slug>`, worktree
`<repo>/.worktrees/<phase-slug>`, base `main`. `deliver run` handles landing from the
phase worktree. The Landing section names branch, worktree, base and repo
only. `orchestra.toml` `[land]` configures the adapter and `[checks]` and
`[levels]` configure the checks. Deliver applies the configured merge policy
after required CI passes. Report the result `deliver run` prints.
Incidental work has no Landing section. A phase body that omits
Landing is not ready for deliver.

A one-shot that fits in one chat and is not an interrupt gets no
records. An interrupt or a chore that may span chats gets
`kind=incidental` on its **own** subject. Subagents must not call
`canon` (single-writer store).

## Planning artifacts

The authorized parent publishes planning artifacts into the bound
store. Markdown, HTML, Mermaid, JSON, text, SVG, PNG, JPEG and WebP
are accepted. Publication works before an effort exists. Lists and
history return metadata only. Exact bytes come back from export.

```bash
orchestra artifact publish layout-a proposal.md
orchestra artifact associate <revision-id> --effort <effort-slug> --phase <phase-slug>
orchestra artifact publish layout-a proposal.md --supersede <revision-id>
orchestra artifact list
orchestra artifact history layout-a
orchestra artifact export --id <revision-id> --output preview.png
```

The dashboard exposes four read-only endpoints for the bound store.

| Endpoint | Response |
|---|---|
| `GET /api/artifacts` | One entry per subject, newest first, with its latest revision, revision count, links across all revisions, and active blueprint pins. |
| `GET /api/artifacts/history?subject=<subject>` | Revisions newest first, with their ordinal, links, pins, and whether the content changed. |
| `GET /api/artifacts/content?revision=<id>` | The same verified bytes as export, with the format's media type and sandbox headers. Superseded revisions remain readable by ID. |
| `GET /api/artifacts/compare?base=<id>&head=<id>` | Line hunks and counts for text, or visual mode for raster images. Equal digests return no hunks. |

Unknown subjects or revisions return 404. Comparing revisions of different
subjects returns 400. Corrupt records or bytes return 500 with the affected
record ID. Content errors also carry the sandbox CSP and `nosniff`.

A blueprint pins immutable revision IDs in `artifact_pins`. Hash with
`orchestra blueprint-hash <blueprint-body.md> --artifact-id <revision-id>`.
Publishing a successor leaves the pin valid. Briefs render text and
name `orchestra artifact export --id <revision-id>` for binary pins.
Consumers resolve those pins from the store. Planning writes no
worktree, artifact commit, or cleanup.

Historical path pins stay readable until an operator migrates them.
Dry-run first, then apply after a backup:

```bash
canon backup
orchestra plan migrate-artifacts
orchestra plan migrate-artifacts --apply --json
```

The dry run inventories tracked files under `.orchestra/artifacts/`
and `docs/plans/`, historical blueprint paths, and the revised
planning-system design. `--apply` writes verified mappings, publishes
`planning-system-decisions`, and reports that exact ID. Repeating the
run creates no duplicate revisions. Restore a backup by copying the
backup file over `.canon/canon.db`. Keep the historical files until
every consumer verifies the mappings. A damaged migrated pin fails
even when a local copy remains.

A superseded blueprint whose original bytes no longer exist anywhere in git
history stays unresolved. Pass `--accept-unrecoverable <blueprint-id>`
(repeatable) to leave it unpinned. Acceptance applies to that run only and is
listed as `accepted_unrecoverable` in the report. It is refused for an active
blueprint, one whose bytes resolve, or one that another record references.

After this repository's artifact-pinning phase merges, the authorized
parent runs that backup and migration on the bound project store and
confirms the reported `planning-system-decisions` ID before phase 69.

## Deliver run

`orchestra deliver run <phase>` builds a planned phase from one command. A
Python loop owns the workflow. Agent CLI jobs do only the build, fix,
resolve, repair, review and outcome work, under your login for that CLI.

It refuses a phase with no active blueprint, no work item, a failing
`blueprint check` or no `## Landing` section. A refusal writes no record.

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
- `orchestra deliver cancel <phase>` stops an active detached worker.

A second run reads the store and git and continues from the first unfinished
step. A repair round that ends with `contract-contradiction` keeps blocking
later runs. After a human fixes the cause, run
`orchestra deliver resolve <phase>` to record a correction of that repair
pass. The command fails when the phase has no active contradiction. Then run
`deliver run` again so verification starts at the current HEAD.

Progress goes to stderr and `run.log`. The same directory,
`<git-common-dir>/orchestra/deliver/<phase>/`, also holds `run.json` (pid, stage,
status, CLI flags, and any quota wait), `events.jsonl` (structured events), and
`jobs.jsonl`. Each attempt appends a start line before the runner and an end
line after it. The end line has the role, status, runner, model, tokens, cost,
duration, pick, and the bare prompt and transcript filenames.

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

| Adapter | CLI | Review, outcome and triage jobs | Other jobs | Usage reported |
|---|---|---|---|---|
| `claude-cli` | `claude -p` | No edit tool | Edit tools | Tokens and cost |
| `codex` | `codex exec` | `--sandbox read-only` | `--sandbox workspace-write` | Tokens |
| `cursor` | `cursor-agent -p` | `--mode ask` | `--force` | None |

The model of the runner goes to its adapter. `claude-cli` jobs load no MCP
server. `codex` jobs ignore your Codex user config. They have network access and
can write to your user cache directory.

### Runner pools

An `[agents]` table in `orchestra.toml` replaces `[deliver] adapter` and `model`.
Setting either key beside it fails config load. An untracked
`orchestra.local.toml` in the primary checkout may set `[agents]` and
[dashboard merge access](docs/guides/private-dashboard-hosting.md#allow-merge-actions-on-a-delivery-machine).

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
| outcome, triage | `roles.outcome`, `roles.triage`, else the review tier |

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
| `weighted` | A random runner, by `weight` |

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
`claude-cli` also denies `canon` and `orchestra` to the job.

### Sandboxing and write checks

By default (`[deliver] sandbox = "required"`), each agent job runs inside an OS
write sandbox with no extra packages to install: Linux Landlock on Linux/WSL2
(kernel 5.13+) and `/usr/bin/sandbox-exec` (Seatbelt) on macOS.

- Edit jobs may write only to their assigned worktree(s), a per-job temporary
  directory, user tool caches (`$XDG_CACHE_HOME`, `$XDG_DATA_HOME/uv`), the
  adapter's CLI state, and any paths listed in `[deliver] sandbox_writable_paths`.
- Read-only jobs (`review`, `outcome`, `triage`) get no worktree write access.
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
```

A build job runs the command of each `builder_checks` entry before it finishes. A
fix or repair job does not. List suites that a change to one file can break
anywhere, such as architecture guards. The command must hold no placeholder.

### Review and checks

After the last task lands, the review runs first. The blocking `phase-verify`
checks start only when the review passes, so a repair of a review finding does not
waste a suite run. After a failed check, the driver repairs it, runs that check
again, reviews the repair, then runs the other checks at the new head. A phase
needs a passing review and passing checks at the same head.

A review after a passing review reads only the later changes. A finding outside
them becomes a follow-up idea. The review reads the whole phase again after a merge
into the branch or a newer blueprint.

### Stop events

Deliver records the reason for a BLOCKED event in `fields.reason`.
`environment` and `base-failure` give the event owner `environment`. All other
reasons give the owner `contract`, including `unspecified` for a job blocker
without a recognized kind. A check that also fails at the merge base keeps its
check-run owner `outside-the-diff`.

## Deliver merge

With a merge-evidence adapter configured, deliver waits for required CI on the
published head. It can rerun checks that passed at the same head in
`phase-verify`, then repair a remaining failure and publish the verified head.
Deliver updates the branch from `main` when the pull request conflicts or both
branches changed the same file.

`orchestra deliver merge <phase> --head <sha>` requests squash merge for that
head. An active run reads the request, and an idle phase starts a detached run.
`orchestra deliver merge <phase> --cancel --head <sha>` cancels the request for
that head. A new head
requires fresh approval. A blocked decision prevents merge.

This repository sets `[land] merge = "human"`. Deliver closes a merged phase and
reads the `post-merge` workflow for the merge commit.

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
[docs/review-rules.toml](docs/review-rules.toml) and includes that file in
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

A phase gets a visual review when its diff touches a path in the `scope` of
`check`. Other phases get no visual section and need no `visual:` line.

The capture writes each screen at 390 and 1280 pixels wide. Orchestra pairs
each after image with the image from the merge base. The review gets only the
images whose pixels changed and the new images. The report shows every
screen at both widths, with the changed screens first. It runs the check once at the merge
base in a detached worktree, after `[deliver] worktree_setup`, and keeps the
result under the delivery log directory by merge-base SHA. When that capture
fails, the screens have no before image. The brief states the reason.

The first and the repeat review briefs then hold a `## Visual evidence`
section. It lists the path of each changed or new after image and its before
image. Orchestra copies the before images to `.suite/capture-base/` and the
after images to `.suite/capture-head/` in the phase worktree. The review job
reads these copies, and the recorded pass covers them. The review job reads
images, not the video.

Before the review, and before it reuses a recorded pass, Orchestra reads
`output_dir` at the phase head. A recorded pass covers only the images that
the reviewer got. When they differ, Orchestra runs the review again. When the
output is absent, or its manifest names another revision, Orchestra runs `check`
once through the phase-verify level run and reads the output again. When it is
still unusable, the delivery stops with an error and no review passes.

A review of listed screens must carry an `integration.visual` line that names
each listed screen by its image file name. A review that omits a listed screen
is invalid. When no screen changed, the line says so.
Without `runner_tag`, any runner can take the review. With it, a pool in which
no runner has the tag stops the review with an error that names the tag. Tag a
runner only after it has read one image successfully. With no `[agents]` table,
the single configured runner is the pool.

`orchestra levels record` refuses a review of a phase that needs a visual
review, because the command has no visual evidence. Use `orchestra deliver`.

The review job does not start the fixture server or Playwright. Orchestra runs
the capture check before the review, and the other `phase-verify` checks after it.

### Visual report

The visual report gives a person the same screens as the review. It is one HTML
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

## Parked ideas

A `composer:idea` parks deferred work on an effort until it is
promoted or dismissed. `align` starts a parked idea when the user says
go. Park = create; promote = supersede to `promoted` then a new phase
(or an incidental work-item when that kind fits); dismiss = supersede
to `dismissed`.

```bash
canon create --type composer:idea \
  --subject "<item-slug>" \
  --payload '{"effort":"<effort-slug>","status":"open","source":"<optional>"}' \
  --body "<parked description>"

canon list --type composer:idea \
  --where payload.effort=<focus> --where payload.status=open --state active

canon supersede --type composer:idea --id <id> \
  --expected-revision <revision> \
  --payload '{"status":"promoted","phase":"<phase-slug-or-empty>","effort":"<effort-slug>"}'

canon supersede --type composer:idea --id <id> \
  --expected-revision <revision> \
  --payload '{"status":"dismissed","dismissed_reason":"<reason>","effort":"<effort-slug>"}'
```

## Skills in this pack

- `align`
- `plan`
- `deliver`
- `close`
- `init`
- `triage-ideas`
- `analyze-sessions`

Each `SKILL.md` holds the steps of its skill. The shared rules come from
`orchestra workflow brief --skill <name>`. The brief sections live in
`orchestra/conductor/briefs/sections/`.

## CLI

The `orchestra` console script (and `bin/orchestra` in a checkout) dispatches
subcommands and shells to `canon` for store reads/writes:

| Command | Effect |
|---|---|
| `install` | Install the payload for one or more agent hosts. |
| `handoff` | Print the handoff markdown. Writes no file. |
| `view` | Print the `plan`, `status`, `verification`, or `stops` view. Writes no file. `view stops` counts only the stops that reach you (`BLOCKED` events). It prints `owner reason count hours` rows. A `BLOCKED` event with no reason has reason `untyped`. One with no owner has owner `unknown`. `FAULT` and `REFUSED` events are not counted. `--json` adds `reason` to each row. |
| `brief` | Print one work-item's brief. Writes no file. |
| `status` | Print one line per effort with running, ready, and needs-you counts; `--count` prints the total needs-you count, including the project item for ideas to triage. Writes no file. |
| `hook-start` | SessionStart hook: inject the handoff. |
| `hook-stop` | Stop hook: validate, and block only on errors new to the session. |
| `hook-edit` | PostToolUse hook: run the edit checks and return failures as feedback. Never blocks. Writes no records. |
| `sessions` | Summarize Claude Code session transcripts. |
| `workflow brief` | Print the shared rules for one skill. |
| `wave` | Start, end, and resolve the task waves of a phase. |
| `task` | Land one task, or name the step where an interrupted task resumes. |
| `review-brief` | Build the phase-end reviewer brief from records and a diff. |
| `deliver` | `run` builds, verifies and lands a planned phase. `respond` handles external review comments on its pull request. |
| `artifact` | `publish`, `associate`, `list`, `history` and `export` planning artifacts in the bound store. |
| `blueprint check` | Check a phase blueprint and its work items against the rules for its `template_version`. Version 2 adds nested contract and proof lines, `edit` and `new` touchpoints, `### Dependents`, `none` under `### Open questions`, and work-item `touches` with `depends_on` for overlaps. Writes no records. |
| `blueprint-hash` | Print `contract_sha256` for a blueprint body. Pass `--artifact-id` for revision pins. |
| `plan scaffold` | Print the blueprint skeleton for a phase. |
| `plan migrate-artifacts` | Inventory historical artifact pins, or import them after a backup with `--apply`. |
| `levels` | Run, start, poll, collect, cancel, and record the checks bound to a trigger, run one level by name, check CI parity, and propose a starting catalog. |
| `gate` | Check that work-items are done and each blocking verification-plan obligation holds at `--cwd`'s HEAD when given; exit 1 and name each missing term. |
| `repair` | Plan, start, and conclude parallel repair rounds with convergence circuit-breaking. |
| `land` | Run the phase gate (or publish a `--draft` PR with blockers), push the phase branch, open a PR with the proof packet and stabilize log, and wait for GitHub checks. |
| `close` | After the pull request merges, close the phase and remove its worktrees and branches. |
| `store` | Resolve the bound store and run `canon` through it. |
| `project` | `add`, `list` and `remove` the projects that the dashboard can switch between. |

`orchestra land --phase <phase> --cwd <phase-worktree>` runs
`orchestra gate <phase>` first. When the gate fails, it prints each
missing term, exits 5, and pushes nothing. It checks the HEAD of
`--cwd` and reads the check catalog from that worktree's
`orchestra.toml`. Exit codes: 0 landed (adapter success), 1 the adapter
did not succeed (a PR may exist), 2 usage error, unknown phase or
config error, 5 the gate failed and nothing was pushed. It builds the
proof packet of a blueprint phase at the worktree's current commit. It
requires a configured `[land].adapter` in `orchestra.toml`. With
`github-pr`, it pushes the branch,
opens the PR with the packet body, and reports the completed check runs
and commit statuses. The deliver merge loop applies the merge policy separately.

`orchestra verify` runs tuner, the evidence CLI. Flags live in each
subcommand's `--help`:

| Command | Role |
|---|---|
| `verdict` | Re-execute frozen oracle tests at two revisions |
| `runner-template` | Print a shipped runner template argv as JSON |
| `attest` | Emit or verify a signed verdict attestation |
| `lint` | Report no-assert witnesses, new skips, or claim wording |
| `claim` | Author manifest claims |
| `freeze` | Record oracle file hashes into the manifest |
| `audit` | Advisory: label diff blocks; optional mutants and probes |
| `trail` | List evidence-observations from the store |
| `bind` | Attach an observation to a claim under pinned revisions |
| `ingest` | Write check-runs from a bundle file or from the CI artifacts of a commit |
| `unbind` | Retire a binding |
| `recheck` | Re-judge a claim under its active binding pins |
| `assertion-red` | Classify check-run JSON as assertion-level red (exit 0/1) |

`verdict` does not read a workflow store for its gate answer.
`trail`, `bind`, `unbind` and `recheck` use the work repo's `.canon/`
store when present.

## Web dashboard

`dashboard/bin/web` runs the web dashboard through `uv` for the repo of the
current directory. It serves the snapshot of the store on a loopback port.
Pass `--port N` to pick the port.

When `[land].adapter` is `github-pr`, the server reads pull request states with
one `gh pr list` call in the background and reuses the answer for 60 seconds.
A failed or missing `gh` shows the state as unknown.

To keep the dashboard on an always-on VM and reach it over Tailscale, follow
[Private dashboard hosting](docs/guides/private-dashboard-hosting.md).

### Projects

One dashboard can serve many repos. Each repo keeps its own store. The registry at
`~/.canon/projects.json` lists the repos and gives each one a permanent id.

```bash
orchestra project add ~/code/billing
orchestra project add ~/code/web --id storefront --name "Storefront"
orchestra project list
orchestra project remove storefront
```

`add` registers the primary checkout, so you can run it from a worktree. The default id
comes from the directory name and does not change later. `add` refuses a repo without a
store, and a repo that shares its record database with a registered project. Two repos with
the same directory name share one global store. `remove` changes only the registry.

If you move a repo, remove the project and add it again with the same `--id`.

The dashboard serves the repo it starts in at `/` and each registered project at
`/p/<id>/`. The top bar shows a project selector when there is more than one project.
A project opens on its first request. A project that cannot open shows its error in the
selector, and the other projects keep working. You can register a project while the server
runs. If the dashboard starts outside a repo, `/` serves the first registered project that opens.

A project path always uses the store that the repo binds. It ignores `$CANON_STORE` and
`$ORCHESTRA_STORE`, which affect only the repo at `/`.

### Local dashboard service

On Linux or WSL with a running systemd user manager, install the dashboard
from the primary Orchestra checkout. Git, Node/npm, and uv must be on your
PATH. The service starts with your user manager and listens on loopback.

```bash
dashboard/bin/deploy install
dashboard/bin/deploy status
dashboard/bin/deploy update
dashboard/bin/deploy rollback
```

Open <http://localhost:8765/>. If a development server already uses that port,
stop it or pass `--port N` before the subcommand. Use the same port for all
commands for that installation.

`update` fetches `origin/main` and builds a wheel in an isolated checkout.
It starts the candidate on a temporary loopback port and checks that it
serves the built UI and can read Work. It then restarts the service on its
usual port and restores the previous release if that check fails again.
The service uses the primary checkout and Canon store selected during install.
Releases live under `$XDG_STATE_HOME/orchestra/dashboard` (default
`~/.local/state/orchestra/dashboard`). Deployments perform no Canon migration.

Run `dashboard/bin/deploy install --auto-update` to enable a user timer that
checks for merged changes about every five minutes. Rollback pauses automatic
updates. Run the same install command to resume them. The timer skips a
failed commit until `origin/main` changes. Run `dashboard/bin/deploy update`
to retry it manually. The open page continues to refresh plan and progress
data. Reload the page to pick up new dashboard code. View service logs with
`journalctl --user -u orchestra-dashboard-8765.service`.

### Store binding

The web launcher (and `orchestra store`) pick **one** store for the git
toplevel — local (`<toplevel>/.canon`) or global
(`~/.canon/<toplevel name>`), never both.

Resolution order:

1. A store path passed by the caller.
2. `$CANON_STORE` (a store directory).
3. `<toplevel>/.canon/store-binding.local.json` (gitignored override).
4. `<toplevel>/.canon/store-binding.json` (committed default).
5. Default: local if it has `config.json`, else global if it has
   `config.json`. If neither exists, opening the store fails.

Binding files are JSON: `{"store":"local"}` or `{"store":"global"}`.
A set binding that points at a path without `config.json` fails; it does
not fall through to the other store. This repository pins local in
`.canon/store-binding.json`.

`orchestra` phase-end verbs (`review-brief`, `gate`, `land`, `close`,
`levels`) take `--store` to name a store repo root. They resolve
the root from `--store`, then `$ORCHESTRA_STORE`, then the cwd. An
explicit `--store` or `$ORCHESTRA_STORE` beats `$CANON_STORE`: the verb
opens the store that root's binding names. It does not change the
process environment, so child commands see `$CANON_STORE` unchanged.

If a personal shell function wraps `canon` and forces
`--store ~/.canon/<name>`, it bypasses this binding for bare CLI
calls. Prefer `command canon`, or pass `--store` from the resolved
target.

The only dashboard write is idea promote and dismiss. The dashboard does not
clear a finding or sign a manual check. Ask a session to do it. The session
runs these commands:

```bash
canon update --type tuner:finding --id <finding-id> \
  --expected-revision <revision> \
  --payload '{"needs":"none"}'

canon correct --type tuner:check-run --id <check-run-id> \
  --payload '{"signed_by":"<signer>"}'
```

The launcher finds `uv` in this order:

1. `$ORCHESTRA_UV`.
2. `uv` on `PATH`.
3. `~/.local/bin/uv`.

If the launcher finds no store or no `uv`, it prints the reason and exits.

### Merge evidence

Set `[merge_evidence]` and `adapter = "github-actions"` in `orchestra.toml` to
read CI evidence independently from the landing adapter. After
`orchestra land --phase <phase>` publishes the pull request, run
`orchestra merge-evidence --phase <phase>`. Run it again after checks finish,
after a rerun, or after the pull request head changes.

The GitHub landing adapter waits for CI if you omit `[merge_evidence]`.
With `[merge_evidence]` set, use `merge-evidence` to check CI after publication.
The GitHub Actions evidence adapter requires configured checks on the PR head.
It reads check-runs and statuses for the exact PR head SHA. A result that covers
another SHA never counts: the recommendation stays unresolved.
Required results on GitHub's test merge commit leave the recommendation unresolved.

The command records the observation in Canon and prints the recommendation,
phase verification result, required checks, and run links. Exit status 0
means the evidence is ready for human merge approval. Exit status 1 means
the evidence is blocked or unresolved. Exit status 2 means the command failed.

### Signing key for post-merge and scheduled levels

The `post-merge` and `scheduled` workflows run `orchestra levels run --level <name>`
and upload the signed bundle as the artifact `tuner-bundle-<name>`. They sign with
the repository secret `TUNER_SIGNING_KEY`. Without the secret, the level runs and the
job fails with an error that names the secret. A pull request never runs these workflows.

A human sets up the key once:

```bash
ssh-keygen -t ed25519 -N "" -C orchestra-ci -f ./orchestra-ci-key
gh secret set TUNER_SIGNING_KEY < ./orchestra-ci-key
printf 'orchestra-ci namespaces="tuner-check" %s\n' "$(cut -d' ' -f1,2 ./orchestra-ci-key.pub)" \
  >> .tuner/allowed_signers
rm ./orchestra-ci-key ./orchestra-ci-key.pub
```

Merge the `.tuner/allowed_signers` change to the default branch. Ingest trusts only
the signers on that branch. Then run `orchestra verify ingest --commit <sha>` to
read the bundles of a merged commit. `.tuner/allowed_signers` is part of the
trust surface and edits to it are surfaced in Proof Packets and Reviewer briefs.

## Testing

Run affected tests in the task worktree. For changes to
`orchestra/conductor/briefs/sections/` or the reviewer generator
(`python -m installer.agents --write`), run the behavior's contract tests,
`tests/skills/test_skill_portability.py`, `tests/conductor/briefs`, and
`tests/installer`. Run them before phase review.

Run the pinned Ruff lint and formatting checks locally:

```bash
uvx ruff@0.13.1 check .
uvx ruff@0.13.1 format --check .
```

Use `uvx ruff@0.13.1 format .` to format Python files.

Check import boundaries with:

```bash
uv run lint-imports --no-cache
```

The contracts in `pyproject.toml` are the boundary. They keep dependencies
pointing from the CLI and session hooks down through the read models to canon
and tools. A failing contract exits non-zero.
[tests/guards/test_boundaries.py](tests/guards/test_boundaries.py) exercises the
contracts with a planted upward import and a planted dashboard import.

Run the full Python suite with these pytest commands. Canon and Tuner have
their own fixture boundaries.

```bash
uv run pytest -q -n auto --confcutdir=tests/canon tests/canon
uv run pytest -q -n auto --confcutdir=tests/tuner tests/tuner
uv run pytest -q -n auto tests/guards
uv run pytest -q -n auto tests/conductor
uv run pytest -q -n auto tests/deliver
uv run pytest -q -n auto tests/skills
uv run pytest -q -n auto tests/stage
uv run pytest -q -n auto tests/score
uv run pytest -q -n auto tests/composer
uv run pytest -q -n auto tests/dashboard
uv run pytest -q -n auto tests/tools
uv run pytest -q -n auto tests/installer
uv run pytest -q -n auto tests/evals
uv run pytest -q -n auto tests/interfaces tests/boundary_failures tests/record_readers
uv run pytest -q -n auto tests/integration
uv run pytest -q -n auto tests/packaging
```

[tests/integration/test_profile_seeded_repos.py](tests/integration/test_profile_seeded_repos.py) needs
`go`, `npm`, and `cargo` with `clippy` and `rustfmt` on `PATH`. It fails, and
does not skip, without them.

Run the full suite at phase end or when changing shared config, store code, or
CLI entry points. Build the dashboard frontend before running the dashboard
suite and the packaging suite. The packaging suite fails when
`dashboard/frontend/dist/index.html` is missing and names `npm run build` in
`dashboard/frontend`. CI runs the catalog's suites in parallel on PRs, pushes to `main` and
`phase/**`, and manually triggered runs. The split suite logs report total
pytest time and list test calls, fixture setups, and teardowns that take at
least one second.

For a before-and-after comparison, use the same test selection, Python version,
and worker count on the same machine.

### Keeping local verification responsive

[Levels](orchestra/conductor/verification/levels/budget.py) runs **one dynamic
check at a time per host**, including the Python suites, frontend tests, wheel
smoke test, base replay, diff coverage and sensitivity. Parallel deliveries
can still build, run static checks and review. A dynamic check takes the slot
after scope and reuse decisions and releases it after its last attempt.
Edit hooks retain their own short deadlines.

The CLI, detached workers and this repository's [direct pytest `-n auto`
runs](tests/worker_budget.py) use the same OS lock on
`/tmp/orchestra-verification-v1`, independent of checkout, home or scratch
directory. The directory can persist. **Do not delete it** to clear a queue.
The kernel releases the lock when the owner exits. Processes in separate
mount namespaces need the same local directory mounted at
`ORCHESTRA_VERIFICATION_LOCK_DIR` to coordinate. An inaccessible lock fails
the check rather than running unbudgeted.

Levels requests half the available CPUs (rounded down, minimum one) for
automatic pytest workers. Set `PYTEST_XDIST_AUTO_NUM_WORKERS=4` to request
fewer. Child test runners inherit admission instead of queuing behind
themselves. The lock coordinates cooperating processes. Explicit worker
counts and tools launched outside levels can still use more CPU and disk.

`orchestra deliver run` owns delivery verification. It starts each check
level, waits for it, and collects the result. Do not start or collect levels
by hand during a delivery. While detached phase verification is running,
open `<git-common-dir>/orchestra/deliver/<phase-slug>/levels.json`. Get
`<git-common-dir>` with `git rev-parse --path-format=absolute --git-common-dir`.
Use the file's `run_id` and `worktree` values for `<run-id>` and
`<phase-worktree>`. The driver removes the file when the run finishes.

Run `orchestra levels poll --run-id <run-id> --cwd <phase-worktree>` to inspect
the run. It reports `state: running` with `queued_check` while the check waits
for the slot. Use `orchestra levels cancel --run-id <run-id> --cwd <phase-worktree>`
to cancel it. Waiting adds to elapsed delivery time. Check timeouts and level
execution budgets exclude it. Results report `queue_s` separately from
`duration_s` when a check waited.

Pytest removes passing tests' temporary directories. On Linux, when an
executable tmpfs has enough free space **and** the host has spare memory,
use a private `TMPDIR` for disposable test data. Do not move the real Canon
store there. Check free space first. A full tmpfs can fail tests or force
swapping. Limit Git discovery inside the scratch directory so a test outside
a repository doesn't get an extra mount-boundary error line.

```bash
(
  scratch=$(mktemp -d /dev/shm/orchestra.XXXXXX) || exit 1
  trap 'rm -rf -- "$scratch"' EXIT
  export TMPDIR="$scratch" GIT_CEILING_DIRECTORIES="$scratch"
  /usr/bin/time -f 'wall=%e user=%U sys=%S outputs=%O' \
    uv run pytest -q -p no:cacheprovider \
    tests/boundary_failures/test_record_route_failures.py -k every_route_names
)
```

For a disk baseline, create the scratch directory with `mktemp -d` instead.
Compare the median of at least three runs, checking test counts and results as well as wall time,
CPU seconds (user + system) and filesystem output blocks. Compare idle runs
separately from concurrent ones. Use `orchestra levels stats` for per-check
history. Investigate regressions with `--durations=20` before raising limits.
Use the in-process `cli` fixture for setup, `run_cli` for process-boundary
tests, and independent copies of a seeded store for destructive cases.

For a speedup target, divide the measured time by the target factor and
compare that budget with the longest unavoidable wait **in each sequential
group**. For example, [Canon](tests/canon/test_ops_per_task.py) sleeps 1.1 s
to order records, [Tuner](tests/tuner/test_meta_base_replay.py) exercises a
1 s timeout, and [Orchestra](tests/conductor/test_edit_runner.py) exhausts a
3 s shared budget. Those waits need at least 5.1 s in serial check order,
even with unlimited workers.

On 2026-12-12, before the catalog split, the median sum of passing Python
suite durations was 302.39 s (20 recent phase heads). A 100× improvement would
require 3.02 s. Including the five meta-checks brought the median to 640.47 s.
A 6.40 s budget would leave only 1.30 s for everything beyond
those waits. To recompute these local measurements, run
`canon list --type tuner:check-run --where payload.trigger=phase-verify --full --format ndjson`.
Group by phase and revision, keep heads with one timed record per automated
check and three passing suites, and take the latest 20 by recording time.
Changing the timing tests or the check schedule changes the bound. Keep
real timeout coverage and measure meta-checks separately.

### Verification checks

The [check catalog](orchestra.toml) has a Python check for each subsystem,
with shared checks for architecture guards and interface contracts. The
`phase` level uses each check's scope to select suites for the branch diff.
PR CI runs the full set. Land runs only static checks, because `phase-verify` and
CI already run the suites. The scheduled level runs the split suites
and rebuilds the coverage map. At `task-close`, the `task` level runs static
checks, `test-impacted`, and meta-verifiers on the task diff.

The `frontend-e2e` check runs after the frontend build and Playwright Chromium
installation at phase verification. The `canon-validate` check runs at
phase verification against the repository's bound store. CI runners lack that
store.

`test-impacted` reads the coverage map and runs the test files that cover each
changed or deleted source file, plus each test file the task diff or the phase branch adds
or changes. It also runs the guard tests named by `[verify.test-impacted].always`
(`tests/guards/**` and `tests/deliver/test_deliver_guard.py`). Those tests read source as text,
so coverage never records the link. Selected files run in separate `pytest -n auto`
calls, one per coverage-map batch `--confcutdir` and per `conftest.py` directory
that would collide in one process. The check runs the commands of `full_suite`
in any of these cases.

- A changed or deleted Python file has no map entry, and no test or mapped source names that file.
- A map entry for a changed file names a test path absent at the tested revision.
- A changed or deleted file that is not Python has no map entry, sits inside a `source_roots`
  directory, and no test or mapped source names that file. Code there loads schemas
  and templates at run time.
- The diff changes or deletes `orchestra.toml`, `pyproject.toml`, `uv.lock`, or a `conftest.py`.

When the full suite runs, the check summary names the path that forced it. The
check runs every `full_suite` command, even after a failure. For each failing
command, the summary gives the exit code, up to 10 failed test names and the last
40 lines of output. Each `full_suite` command must run pytest from the repository
root, and all of them must share one pytest root directory. The check compares
failed tests by the names that pytest prints. The `test-impacted` check timeout is long enough for that
suite. A changed file that is not Python, has no map entry, and sits outside
both `source_roots` and the test roots selects no tests. An unmapped non-Python file under a test root,
including a fixture, runs the test files in its own directory. When that
directory has no test files, it runs the test files of the coverage-map batch
that contains the file. The coverage map records `.py` sources only, so it
cannot name the tests that read a fixture.

The check fails, and names `orchestra coverage-map fetch`, when the map is missing or
malformed, or when its commit is more than `max_map_age_days` behind the tip of `base`.
A quiet `base` never ages the map. The check also fails when the `base` branch does not
resolve locally, or when the map's commit is not in the clone.

`[verify.test-impacted]` holds these required keys. None has a default.

- `base`: the branch that the map is built on and that the phase branches from.
- `source_roots`: the directories whose non-Python files the code loads at run
  time, such as package data. `tests/` is not a source root: an unmapped fixture
  does not force the full suite, and it runs the tests in its directory or batch.
- `full_suite`: the command checks that the fallback runs.
- `max_map_age_days`: how far behind the tip of `base` the map's commit may be.
- `batches`: the pytest argument lists that `coverage-map build` runs, one per suite.

The optional `always` list holds globs for test files that run on every impacted check.

`orchestra coverage-map build --out <path>` writes a file-level map. Each source file names
the test files that execute it, and the map records the commit it was built at.
The `scheduled` level runs that build, and the scheduled CI job uploads the map.
`orchestra coverage-map fetch` uses `gh` to store the newest map from the latest
successful run of the `schedule` workflow in `[ci.workflows]`, on the `base` branch.
`deliver` fetches that map at the start of a phase when the stored map is missing
or stale. A failed fetch leaves the later task-close check to fail and name the fetch. It
stores the map as `coverage-map.json` beside the canon store. Selection reads that file.
Fetch refuses a malformed map.

A check opts into the cache with `cache = true`. At `task-close` and
`phase-verify`, an unchanged key skips the check. The recorded run is a pass
with `reused_from` set to that earlier run. The key is the check name, the
check definition in `orchestra.toml` (command or plugin, cwd, timeout, scope,
`inputs`, and `tools`), the Python version, the `--version` of each tool in
`tools`, the blobs of `orchestra.toml`, `pyproject.toml`, and `uv.lock`, and a
hash of the files matching `inputs`.
With no `inputs`, that hash covers the whole tracked tree. A plugin check also
includes the resolved base commit and the head tree. A changed definition,
input, policy file, or tool version re-runs the check. A tool that fails to
print a version makes the check run. The lookup uses a passing, non-flaky
check-run of the same phase, check, and trigger. Test selection applies at task
close. `phase-verify` keeps the three full test checks and can reuse their cached
results. CI runs the full suite.

`orchestra levels parity` fails when CI has no run line for a command check of a
`land` level or of `[ci] checks`. List each check that CI must run and land does not
in `[ci] checks`.

When every work item is done, `deliver` runs the checks bound to
`phase-verify` — agents must not waive them; a human changes `[checks]` and
`[levels]` in `orchestra.toml` instead.

`[checks.<id>]` fields:

| Field | Values | Behavior |
|---|---|---|
| `kind` | `static`, `dynamic`, `review`, `human` | What the check proves |
| `command` or `plugin` | string | Exactly one. A command runs in a shell. A plugin names an installed `tuner.verify` plugin |
| `cwd` | path | Directory the command runs in, relative to the repo root |
| `timeout` | seconds | Default 1800 |
| `gate` | `block`, `advise` | Overrides the level gate |
| `sarif` | boolean | The command writes SARIF to `{sarif}`. The baseline decides the result |
| `retries` | integer | Extra attempts for a check that is not deterministic. Default 0. A pass after a retry is recorded as flaky |
| `ok_exit_codes` | integers | Exit codes of a `sarif` command that mean it ran. Required when `sarif` is true |
| `cache` | boolean | Default false. At `task-close` and `phase-verify`, skip the check when its cache key is unchanged. Refused together with `sarif` |
| `inputs` | globs | Files hashed into the cache key. Empty hashes the whole tracked tree |
| `tools` | names | Executables whose `--version` joins the cache key, besides Python |

`[levels.<name>]` fields: `trigger`, `budget` in seconds, `checks`, and an
optional `gate` (default `block`). A `post-merge` or `schedule` level also
needs `area`, the subject of a `composer:area`. Other levels refuse `area`. Every check fails closed: a config error,
a missing plugin, a crashed runner, or a timeout never passes. A failed command
check records the last 4000 characters of its output in its check-run body.
Loading fails with an error that names `[checks]` and `[levels]` when
the retired stage, suite, or land-check sections are present.

`orchestra levels init` prints a starting catalog for the Python, Node, Rust,
and Go projects that git tracks, at the root and up to two directories below.
It proposes only tools that the repo configures; `Cargo.toml` and `go.mod`
count as configuring their standard commands. `--write` appends the proposal to
`orchestra.toml` after you approve it. The command writes nothing when
`[checks]` or `[levels]` exists, when it detects no check, or when the result
does not load. A Poetry project also gets a `poetry install` check. When no
Python unit runner can be chosen (no Python, several projects with none at the
root, or a nested Poetry lock), the `[verify.unit]` runner fails every
acceptance test until you replace it. Other stacks plug in through the
`orchestra.tuner.profiles` entry-point group.

`orchestra levels start` returns a `run_id`. Pass `--run-id` to poll,
collect, or cancel a specific run.

`orchestra levels run --level <name>` runs the checks of one level outside a
phase, with the gates and the budget of that level. It writes no records. A
store is optional. Without a readable store, no quarantine applies. A
`task-close` or `phase-verify` level needs `--base`. The output is the
`--trigger` output plus `level`. The command exits 1 when a blocking check does
not pass, or when any check awaits input. It exits 2 and runs no check for:

- an unknown level, or a level that lists no check;
- a missing `--base`, or a `--phase` flag;
- a plugin check in an approve-trigger level, because it needs phase records;
- a `{files}` command that gets no files. Only a check with a `scope` in a
  `commit`, `task-close`, or `phase-verify` level gets files.

Add `--bundle <out> --key <ssh key>` to write a signed result bundle. The bundle
is a JSON list of check-run payloads, each signed in the `tuner-check`
namespace. The revision must be HEAD and the worktree must be clean, before and
after the run. A signing failure writes no bundle.

`orchestra verify ingest` writes check-runs from signed bundles. Give one of:

- `--bundle <file>`: ingest one bundle file.
- `--commit <full sha>`: use `gh` to find the finished runs of the
  `[ci.workflows]` files for the commit. Download each `tuner-bundle*` artifact
  into a temporary directory. Read only the regular `.json` files in it. Each
  result revision must equal the commit.

Each result needs a signature from a signer on the default branch. One refused
result writes no record from any bundle. The command exits 1 for a refused
bundle. It also exits 1 when there is no finished run or no artifact, when an
artifact is expired or holds no `.json` file, or when `gh` fails.

After the check-runs, `verify ingest` writes one `tuner:finding` for each failed
blocking check-run of a `post-merge` or `schedule` level. It reads the gate and the area from
`orchestra.toml` at the result revision. An unknown level or check blocks.

- A `post-merge` finding goes to the phase that landed the commit. A `success`
  or `pending` `conductor:landing` matches when the commit or a parent is its `head_sha`, or
  both have the same tree. Without such a match, GitHub names the pull requests
  of the commit.
- With no matching phase or more than one, the finding goes to the level area
  and has an empty effort.
- A `schedule` finding always goes to the level area.

The command exits 1 when it cannot write a finding, for example when the area
record does not exist or GitHub fails. The check-runs stay written. Fix the
cause and run the command again to write the missing findings.

For each failing check, `verify ingest` also opens one `composer:idea` of kind
`repair` with source `check:<check id>`. The idea carries the effort of the
finding, or its area when the effort is empty. A later failure of the same check
adds a line to the open idea and changes nothing else. After you promote or
dismiss the idea, the next failure opens a new one. Run the command again to
open an idea that is missing for an existing finding.

When a `post-merge` failure belongs to a phase, `verify ingest` also writes a
`tuner:escape` if every earlier level passed. It reads the check-runs of the
phase at the triggers `task-close`, `phase-verify` and `land`. It counts the
blocking checks whose `scope` overlaps the failing check; an empty scope overlaps
all. The latest result of each such check at each level must be `pass` or `skip`,
with at least one `pass`. A missing, failed or blocked result means no escape.
The escape lists the passing levels in `earlier_levels`. `schedule` failures and
failures with no phase write none. A repeat ingest writes none.

`orchestra levels tune` proposes level changes as `composer:idea` records. It takes
`--cwd` and `--store`. It never edits `orchestra.toml` or any other catalog file. It
reads the stored check-runs, skipping skipped and reused runs, and the `tuner:escape`
records. Each idea has kind `deliver`, label `tooling` and source `tune:<check id>`.
A check in the catalog gets at most one proposal:

- `fix-flake`: at least 2 flaky revisions in the last 50 runs. A revision is flaky when
  it has both a pass and a fail, or a pass after a retry. `levels stats` uses the same rule.
- `later`: median runtime over 300 s, at least 20 runs, and no failure in its last 20 runs.
- `earlier`: median runtime under 60 s over at least 5 timed runs, and the check appears in an escape.

There is one open idea per check. A rerun updates its body. After you promote or
dismiss the idea, the next proposal opens a new one. With too little data the
command proposes nothing. The output lists each proposal with its check, action and idea.

`orchestra levels stats` prints JSON statistics for each check id in the stored
check-runs. It writes no records. It takes `--cwd` and `--store`. It exits
non-zero when it cannot read the store.

| Field | Meaning |
|---|---|
| `runs` | Check-runs that are not a skip and not reused. All other fields use only these |
| `median_s`, `total_s` | Runtime in seconds |
| `fail_rate` | `fail` results divided by `runs` |
| `flake_rate` | Flaky runs divided by `runs`. A run is flaky when it passed after a retry, or when the check has both a pass and a fail at its revision |
| `blocking_failures` | `fail` results of a check that the current catalog blocks on for the trigger of the run. Past quarantines do not count |
| `caught` | Blocking failures with a fix. A commit between the failing revision and the next pass of the same subject touches the check scope |
| `catch_rate` | `caught` divided by `blocking_failures` |
| `unresolved` | Blocking failures with a next pass, where git cannot resolve one of the two revisions. They are not caught |

A rate or runtime with no data is `null`. A pass that does not descend from the
failing revision, or that has the same revision, catches nothing.

A quarantine runs one check as advisory through a UTC date. A human creates it:

```bash
orchestra levels quarantine --check <id> --reason "<why>" --expires YYYY-MM-DD --approver <name> --key <path>
```

Set up the approver once:

1. Create a key that agents cannot use. Give it a passphrase. Do not add it to an ssh-agent.
   Run `ssh-keygen -t ed25519 -f ~/.ssh/tuner_quarantine`.
2. Add this line to `.tuner/allowed_signers`. Use the `--approver` value as the principal.
   `<name> namespaces="tuner-quarantine" ssh-ed25519 <public key>`
3. Merge the line to the default branch.

The command needs an interactive terminal and asks you to type the check id.
It then signs the record with `--key`. `ssh-keygen` asks for the passphrase on the terminal.
It writes a `tuner:quarantine` record with `signed_by` set to the approver and a `signature`.
It refuses when the trusted file has no line for the approver, or when signing fails.
It also refuses when the new signature does not verify, for example with a wrong `--key`.
A refusal writes nothing.
A new quarantine for the same check supersedes the earlier one.
Only an active, well-formed record whose `signed_by` equals its `approver` takes effect.
Its signature must verify for the approver against a line that names both the approver
and the `tuner-quarantine` namespace. A wildcard does not count.
Orchestra reads the trusted file as committed on the first of these refs that exists:
`refs/remotes/origin/HEAD`, `refs/remotes/origin/main`, `refs/heads/main`.
Level runs, `levels collect`, approve reviews, task close, land, and the phase gate apply it.
The phase gate reads the file only from the repository of the store project root.
No store record selects that repository.
The gate applies no quarantine when the phase Landing `Repo:` line names another repository.
A linked worktree of the store repository is the same repository.
A run that cannot read the store or verify a signature applies no quarantine.
A run warns about each active record it ignores and names the field. An expired record gives no warning.
`.tuner/allowed_signers` is part of the trust surface (`[verification.trust_surface]`).

Limits of the signature:

- Local git refs are not authenticated. A process with git write access can move them.
- The signature does not name a repository, a record, or a signing time.
  A revoked quarantine can be recreated until it expires.
- The signature covers the check id, not the check command.
- A process that can use the key or its passphrase can sign a quarantine.
- A process that controls `PATH`, the git environment, or the Orchestra code can fake the result.
- Review every change to `.tuner/allowed_signers` before you merge it.

After the expiry date the check has its own gate again.
A quarantine does not change `orchestra levels run --check <id>`, which exits by status.
It also does not change the output of the edit hook.

A `sarif` check fails on a finding that
`.tuner/baselines/<check>.json` does not hold. A pass lists baseline entries
that no longer occur. `orchestra levels run --check <id>` runs one check on
the whole tree, writes no records, and exits 1 on any result but pass. A command
check takes no `--revision`, `--base`, `--phase`, or `--store`. A plugin check takes
them with `--phase`. Run it
in CI as `uv run orchestra levels run --check <id>`. `orchestra levels
baseline <check>` rewrites the baseline from the latest such full run. It
refuses when the tree changed after that run. `.tuner/baselines/<check>.json` is part of the trust surface (`[verification.trust_surface]`).

Use temporary stores for tests. To exercise a Tuner technique against this
checkout without recording evidence, point `CANON_STORE` at an empty temporary
directory. [Skill contract tests](tests/skills/test_skill_contract_consistency.py)
check documented Canon invocations against the registered schema modules.

### Meta-verifiers

Five `tuner.verify` plugins check the checks. Each one reads only `base..head`, so it
never reports debt that was already in the repo. `meta-trust-surface` and `meta-test-churn` run at `phase-verify`, and on the task diff at
task close. No level runs `meta-base-replay`, `meta-diff-coverage`, or `meta-sensitivity`.
They are slow and advisory, so run one by hand on a phase branch when you want its report:
`uv run orchestra levels run --check meta-sensitivity --phase <phase>`.

| Check | Question | Disposition |
|---|---|---|
| `meta-trust-surface` | Did the branch edit verification configs, CI workflows or baselines, or weaken lint or type rules? | `block` on unruled suppressions and policy weakenings. Trust-surface edits surface as `trust:*` obligations |
| `meta-test-churn` | Did the branch delete or skip tests, add tests with no assertion, or add mock-heavy tests? | `surface`. A deletion is exempt only when the file is gone at head and one plan sentence says that path is deleted, removed, or absent, or when one sentence says every `test_*.py` file in `tests/` root is moved and the same file name and test name exist under a destination that sentence names |
| `meta-base-replay` | Do the new and changed tests fail when run on `base`? | `advise` until its false positives are fixed |
| `meta-diff-coverage` | Did the tests run the lines and branches the branch added? | `advise` until its false positives are fixed |
| `meta-sensitivity` | Does a test notice when one hunk is reverted or a changed condition is flipped? | `advise` until its false positives are fixed |

An `advise` check reports its findings. It does not block or start a repair round.

`levels start --phase` reads the effort `kind` and the blueprint `domain` once and
passes them to the plugins. A plugin check run without `--phase`, or for a phase
with no effort or blueprint, fails with a reason. No default kind or domain exists.
A Python file counts as a test only when it sits under the pytest `testpaths` (`tests` when
unset). Vitest `*.test.ts` / `*.test.tsx` and Playwright `e2e/**/*.spec.ts` under
`dashboard/frontend` are recognized as tests, but `meta-test-churn`, `meta-base-replay`,
and `meta-diff-coverage` cannot audit that surface yet: a diff with no Python tests or
Python source to judge skips with `not supported for this surface` instead of
`no test diff` or `no tests found for the changed surface`. `meta-base-replay` judges
only tests whose lines the diff changed. A change outside every test function, such as
parametrize data, a fixture or a helper, widens the replay to the whole file, and so
does a deletion outside a test function. A `repair` whose changed test files judge no
test fails. The disposition follows this calibration:

| Meta-verifier | `deliver` (`general`) | `deliver` (`api-data`) | `deliver` (`guard-security`) | `repair` | `refactor` |
|---|---|---|---|---|---|
| `meta-trust-surface` | `surface` (unruled: `block`) | `surface` (unruled: `block`) | `surface` (unruled: `block`) | `surface` (unruled: `block`) | `surface` (unruled: `block`) |
| `meta-test-churn` | `surface` | `surface` | `surface` | `surface` | `surface` |
| `meta-base-replay` | `advise` | `advise` | `advise` | `advise` | `advise` (inverted) |
| `meta-sensitivity` | `advise` (hunk) | `advise` (hunk+mut) | `advise` (hunk+mut) | `advise` (hunk) | skip |
| `meta-diff-coverage` | `advise` | `advise` | `advise` | `advise` | `advise` |
| HEAD and CI integrity | `block` | `block` | `block` | `block` | `block` |

For `refactor`, `meta-base-replay` is inverted: characterization tests are
expected to pass at `base`, and a failure there surfaces a possible behavior change.
`meta-sensitivity` adds capped AST micro-mutation to hunk revert for `api-data` and
`guard-security`. It mutates changed lines only, and judges hunk and mutant cases on a
pool of at most 4 workers. Each worker has its own detached worktree and temporary home.
`[verify.meta-sensitivity] workers = 1` runs those cases one at a time. The caps stay
15 hunks, 20 mutants, and a 90s mutation budget.

HEAD and CI integrity needs no plugin. A `block` obligation counts only a
check-run recorded at the exact `HEAD` of a clean tree. A pass on a stale SHA or a
dirty tree leaves the obligation `not-run`. After landing, `orchestra merge-evidence`
reads CI for the exact PR head SHA. See [Merge evidence](#merge-evidence).

Every plugin returns `skip` with a reason when the diff has nothing in its scope,
and `error` when it fails to run, including a timeout or an unresolvable `base` or
`head`. A plugin failure on a `surface` check is surfaced and
never blocks. `meta-diff-coverage` runs the tests of each unpackaged directory
with its own `conftest.py` in a separate process. The check-run body is JSON: `plugin`, `kind`, `domain`, `base`, `head`,
`summary`, and the finding lists. The Proof Packet and the Reviewer brief show the
`summary` and each non-empty list with its count, capped at 10 lines. The
rest stays in the check-run body.

After a failed review, the next brief keeps Locked Contract, Pinned Artifacts,
Standing Constraints, Architecture Context, and the trust-surface section. It
replaces `## Phase diff` with the repair diff (`## Repair diff`) and the earlier
findings (`## Prior review`), and names `git diff <base>..<phase-head>` for the
full phase range. The brief lists each earlier blocking finding with its task, kind,
requirement, observed text and locations, and the callers of the Python modules the
repair changed (`## Affected callers`). No repair widens the brief back to the full
phase diff. On that review, a new blocking finding blocks only when it restates an
earlier finding (same task, kind and requirement), or names a location on a line the
repair diff added or changed, or in an affected caller. Any other new finding is
recorded non-blocking with a `follow_up:` subject and an open `composer:idea`.
Recorded review bodies are canonical; a body with a blocking finding that lacks its
basis or locations is rejected.

### Regression tests

During planning, identify the failure each requirement's test should catch.
Reuse an existing test when it covers that failure. Extend its cases when the
owning API has a coverage gap.

Cover distinct rule outcomes and edge cases through the owning production
API. For example, test the full phase-gate decision matrix at its
owner and verify that a missing term blocks landing through the
real landing path. Add integration cases when the caller can fail in a
distinct way. Use browser and installed-package tests for behavior that
depends on those environments.

For a repair, the regression case must fail on the bug and pass with the fix.
`meta-base-replay` checks this when you run it by hand: it runs the new and changed
tests at `base`. No local hook, level or task-level gate requires a red run first.
In review, ask what could break while the existing tests still pass
and why the proposed test needs its chosen entry point.

### Type check

Run `uv run basedpyright` to check the paths and rules in
[`pyproject.toml`](pyproject.toml). CI runs the same command in the `types` job.

### Semgrep

Semgrep checks security patterns and Orchestra design rules. CI pins the
engine to 1.186.0 and loads only checked-in rules. Findings in
`.semgrep/blocking/` and `.semgrep/vendor/secrets.yml` fail CI. Scan errors
fail the scan.

The contract is:

- Run external programs through `CliTool`. `tests/guards/test_subprocess_rule.py`
  enforces the import boundary and its existing execution-code exceptions.
  The process rule also checks direct `os` and `asyncio` execution calls
  outside `orchestra/tools/` in product code and scripts.
  The dashboard launcher uses a specific exception to replace its process
  and retain its PID for signal handling.
- Keep data separate from shell syntax. The shell rules flag shell calls
  and formatted command strings. Verification command runners intentionally
  execute shell programs and have specific exceptions.
  In product code, `os.system`, `os.popen`, and
  `asyncio.create_subprocess_shell` match both `orchestra.process-boundary`
  and `orchestra.shell-true`. An accepted exception must satisfy both
  requirements and name both rule IDs in its `nosemgrep` annotation.
- Select product plugins through `orchestra.canon.extensions.resolve_plugin`.
  The import rule covers composer, conductor, tuner, and the plugin catalog.
  Normal imports remain allowed. Test discovery, eval discovery, and installer
  adapters are outside this rule's scope.
- Do not use pickle, dill, shelve, or marshal readers, or unsafe YAML loaders,
  without a reviewed exception. These API checks do not establish input trust.
- Do not commit credentials. The 52-rule secrets snapshot includes its source,
  retrieval date, checksum, and license under `.semgrep/vendor/`.
  The Slack placeholder uses a YAML Unicode escape to avoid a push-protection
  false positive. The upstream, vendored, and parsed-rule checksums are recorded.
- Treat operations as required unless their product contract permits failure.
  Report required failures and stop dependent actions. Use a substitute only
  when the contract defines it. `tests/guards/test_domain_except_guard.py` requires
  each domain handler that does not end in `raise` to have an entry in
  `tests/guards/domain_except.toml`. An entry that catches a store, record
  shape, or broad error names its heading in
  [failure contracts](docs/guides/failure-contracts.md).

Session baseline files are optional. If a baseline write fails, the hook
reports the failure on stderr and continues with the handoff. Without a
baseline, the session-end hook checks all store errors. Session start saves the
store change token and current errors, refreshing a per-store validation snapshot
when available. Session end validates records affected since that token and falls
back to full validation when the token is unusable. Evidence observation
writes through `maybe_record_*` are also optional: failures are reported on
stderr and never change the verification verdict. Strict observation writes
and binding reads raise on invalid stores. With no configured store,
observation writes return `None` and binding reads return `[]`, without a
warning. An explicitly selected store that is missing its configuration is
an error. Tests enforce these behaviors with temporary stores.

Run the blocking scan locally:

```bash
docker run --rm -v "${PWD}:/src" -w /src \
  semgrep/semgrep:1.186.0@sha256:6e1b04340e60e910fbb4ddbf3c857ab0918f064417ad5ac530014ccb3cf8c8f1 \
  semgrep scan --metrics=off --disable-version-check --error --strict \
  --config .semgrep/blocking --config .semgrep/vendor/secrets.yml
```

Without Docker, use `uvx semgrep@1.186.0 scan` with the same options.
CI tests the custom rules first:

```bash
uvx semgrep@1.186.0 scan --metrics=off --disable-version-check --strict --test \
  --config .semgrep/blocking .semgrep/tests/blocking
uvx semgrep@1.186.0 scan --metrics=off --disable-version-check --strict --test \
  --config .semgrep/vendor .semgrep/tests/vendor
```

Each custom rule needs forbidden and allowed examples under `.semgrep/tests/`.
Use `ruleid` and `ok` annotations to assert findings. Rule fixtures contain
intentional violations, so normal scans exclude `.semgrep/`; application tests
remain scanned. A blocking exception needs a rule-specific `nosemgrep` comment
on or immediately above the flagged statement. State the condition that makes
the exception acceptable. Existing code gets no automatic exception. Review
secrets-rule snapshot updates as code changes and update `snapshot.lock`.
These syntax checks can miss aliases and code built from strings. A clean
scan does not prove that the program is secure.

### Wheel check

Run `npm ci && npm run build` in `dashboard/frontend`, then run
`uv run python scripts/wheel_smoke.py` to build the wheel and smoke-test the
install. The script copies `dashboard/frontend/dist` into the wheel and
checks that the installed server answers `GET /` with the built
`index.html`. The default smoke run also checks that the checkout's Git status
stays the same. Pass `--dist PATH` to use another build directory. The
`wheel` job builds the frontend, then runs the same command.

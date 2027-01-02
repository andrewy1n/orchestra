# CLI

The `orchestra` console script (and `bin/orchestra` in a checkout) dispatches
subcommands and shells to `canon` for store reads/writes:

| Command | Effect |
|---|---|
| `install` | Install the payload for one or more agent hosts. |
| `handoff` | Print the handoff markdown. Writes no file. |
| `view` | Print the `plan`, `status`, `verification`, or `stops` view. Writes no file. `view stops` counts only the stops that reach you (`BLOCKED` events). It prints `owner reason count hours` rows. A `BLOCKED` event with no reason has reason `untyped`. One with no owner has owner `unknown`. `FAULT` and `REFUSED` events are not counted. `--json` adds `reason` to each row. |
| `brief` | Print one work-item's brief. Writes no file. |
| `status` | Print one line per effort with running, ready, and needs-you counts; `--count` prints the total needs-you count, including the project item for open ideas with no area. Writes no file. |
| `hook-start` | SessionStart hook: inject the handoff. |
| `hook-stop` | Stop hook: validate, and block only on errors new to the session. |
| `hook-edit` | PostToolUse hook: run the edit checks and return failures as feedback. Never blocks. Writes no records. |
| `sessions` | Summarize Claude Code session transcripts. |
| `workflow brief` | Print the shared rules for one skill. |
| `wave` | Start, end, and resolve the task waves of a phase. |
| `task` | Land one task, or name the step where an interrupted task resumes. |
| `review-brief` | Build the phase-end reviewer brief from records and a diff. |
| `deliver` | `run` builds, verifies and lands a planned phase. `respond` handles external review comments on its pull request. `milestone` runs or resumes a milestone. [`queue`](deliver.md#deliver-queue) runs an ordered list of aligned items. |
| `settings` | `describe`, `validate`, `preview`, `apply`, `reset` and `providers` for scoped settings from `orchestra.toml`, `~/.canon/config.toml` and `orchestra.local.toml`. `providers` lists discovered agent providers. Writes no store records. The settings API cannot change `dashboard.merge_users`. |
| `artifact` | `publish`, `associate`, `list`, `history` and `export` planning artifacts in the bound store. |
| `blueprint check` | Check a phase blueprint and its work items against the rules for its `template_version`. Version 2 adds nested contract and proof lines, `edit` and `new` touchpoints, `### Dependents`, `none` under `### Open questions`, and work-item `touches` with `depends_on` for overlaps. Version 3 adds `### Demonstrations` under `## Contract`; with `[review.tour]` and a touchpoint in the `review.visual.check` scope it needs UI scenarios or `none: <reason>`, and UI scenarios need `[review.tour]`. Version 4 adds `### States and failures` under `## Contract`: `none`, a list of failures, or state tables whose `[risk]` cells each name their own proof. It also reports shape warnings with their stated reasons. Writes no records. |
| `blueprint-hash` | Print `contract_sha256` for a blueprint body. Pass `--artifact-id` for revision pins. |
| `plan scaffold` | Print the blueprint skeleton for a phase. It uses version 4 for a first plan. |
| `plan migrate-artifacts` | Inventory historical artifact pins, or import them after a backup with `--apply`. |
| `levels` | Run, start, poll, collect, cancel, and record the checks bound to a trigger, run one level by name, check CI parity, and propose a starting catalog. |
| `gate` | Check that work-items are done and each blocking verification-plan obligation holds at `--cwd`'s HEAD when given; exit 1 and name each missing term. |
| `idea` | `open` an idea from a title, `research` pins the artifact revisions that answer its question, `answer` stores the answer and closes it, `promote` links a ready idea to one phase or milestone, and `dismiss` closes it with a reason. See [Workflow](workflow.md#parked-ideas). |
| `repair` | Open, reproduce, approve, sign off, and resolve repair records. Also plan, start, and end delivery fix rounds. |
| `land` | Run the phase gate (or publish a `--draft` PR with blockers), push the phase branch, open a PR with the proof packet and stabilize log, and wait for GitHub checks. |
| `close` | After the pull request merges, close the phase, record its `### Measures`, and remove its worktrees and branches. |
| `store` | Resolve the bound store and run `canon` through it. |
| `project` | `add`, `list` and `remove` the projects that the dashboard can switch between. |
| `dev` | `up`, `status`, `logs`, `reset`, `down` and `doctor` for named worktree services. `--json` prints machine output. `--cwd` selects the worktree. |

## Settings

`orchestra settings describe|validate|preview|apply|reset|providers` prints JSON.
`--cwd` selects the worktree and `--revision` reads the project layer at that
commit. `validate`, `preview` and `apply` take `--scope project|global|local`,
an optional `--changes-file` and `KEY=VALUE` changes. `apply` and `reset`
require `--expected-revision`; `reset` takes setting names.

`orchestra settings providers` lists each registered `conductor.agent` provider
with `id`, `installed`, `sign_in`, `sign_in_reason`, `login_instruction`,
effective `enabled`, and `models.{status,models,reason}`. `sign_in_reason` is
null unless `sign_in` is `unavailable`. A factory-load or discovery failure
stores its reason in both `sign_in_reason` and `models.reason`. An unavailable
catalog has a non-empty reason; an available catalog with no models is empty,
not unavailable. The command exits 0 even when a catalog is unavailable.
Discovery does not store, refresh, or write provider credentials, and it does
not run a login flow. `login_instruction` is informational.

Machine defaults load from `~/.canon/config.toml`. Resolution applies built-in
defaults, then project `orchestra.toml`, then `~/.canon/config.toml`, then the
primary checkout's `orchestra.local.toml`, then run overrides. Global and local
files accept only `deliver.job_timeout_s`, `deliver.fix_retries`,
`deliver.poll_interval_s`, `land.merge_timeout_s`, `queue.shutdown_timeout_s`,
`queue.parallel` and `[agents]`. The local file also accepts
`dashboard.merge_users`. Machine files cannot set checks, levels, sandbox,
builder checks, review or land policy. `queue.parallel` defaults to 1 and
accepts 1 to 4; `deliver queue start` and `deliver milestone` use it when
`--parallel` is omitted, and an explicit `--parallel` overrides it for that run.

Settings activate at `phase-boundary` (`deliver.adapter`, `deliver.model`,
`deliver.job_timeout_s`, `deliver.fix_retries`, `deliver.poll_interval_s`,
`land.merge_timeout_s` and every `agents.*` setting), at `next-queue-run`
(`queue.shutdown_timeout_s` and `queue.parallel`) or at `next-command` for the
other settings. The settings API cannot change `dashboard.merge_users`.
`describe`, `validate`, `preview`, `apply` and `reset` include
`agents.enabled_providers`, `agents.models`, `agents.tiers.<tier>.models` and
`agents.tiers.<tier>.weights`. See [runner pools](deliver.md#runner-pools).

## Development runtime

A project declares `[dev]` in `orchestra.toml`. `idle_timeout` is a positive
integer number of seconds and defaults to 1800. Each named service under
`[dev.services]` sets `argv`, `cwd`, `depends_on`, `readiness` and optional
`prepare`. Readiness is `tcp`, `http`, or a command table. Optional `seed` and
`preview` name the disposable seed and the preview service.

`orchestra dev up` starts one healthy environment per resolved worktree.
Competing `up` calls converge on that environment. `status` reports identity,
owner, service health, preview URL and seed. `doctor` checks prerequisites
without starting services. Runtime metadata and logs live under
`$XDG_STATE_HOME/orchestra/dev/<environment-id>/` (default
`~/.local/state/orchestra/dev/<environment-id>/`) with parent-only permissions.

`up` stops the processes left by a failed or stopped environment before it starts
a new one. A startup that times out is rolled back, and the error names each
pending service with its recent log output. Cleanup also stops any process that
still carries the environment's owner marker, even when a recorded process
identity is stale. Stopping an environment during startup ends the waiting `up`
call. Process ownership needs a Linux host with a readable `/proc`, and `doctor`
reports whether the host provides it.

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

## Repair records

- `orchestra repair open "Title" --effort <effort> --observed "What happens" --expected "What should happen"` opens a repair. Use `--area` for a repair scoped to an area.
- `orchestra repair reproduce <slug> --test tests/test_example.py::test_behavior` records the run at HEAD. Use `--command` to supply a command instead. A failed run becomes the repro.
- `orchestra repair approve-exception <slug> --reason "Reason"` records an exception.
- `orchestra repair sign-off <slug> --phase <phase>` records a manual pass at the linked phase's published head. A repair with another proof method needs it before the pull request merges.
- `orchestra repair prove --phase <phase> [--repair <slug>]` runs the regression test of each open linked repair at HEAD and at `base`, and records one check-run for each. Delivery does the same at `phase-verify`. The command exits with 1 when a proof fails.
- `orchestra repair resolve <slug> --resolution <resolution> --reason "Reason"` accepts `cannot-reproduce`, `duplicate`, `works-as-intended`, and `wont-fix`. Supply `--duplicate-of` for duplicates.

Exception approval and sign-off require typing the repair slug in a terminal.
Both record the Git user name.

`orchestra close` stores the merge commit on each linked repair and sets `fixed` when the proof
or sign-off holds for the merged head. A repair that a check opened also waits for that check to
pass on the default branch at a commit that contains the merge commit. The default branch is
`refs/remotes/origin/HEAD` when that ref exists, else the phase's landing base, or `main` when
that base is a `milestone/**` branch. A pass that is reachable only from a `milestone/**`
landing branch leaves the repair open. Once the milestone's content reaches the default branch
by a merge, squash or rebase, a pass at or after that commit contains the merge commit.
`refs/orchestra/milestone/<slug>` keeps the last seen milestone tip for that lookup.
`orchestra verify ingest` includes a `repairs` list when it evaluates pending repairs. Each
entry reports that the repair was fixed or explains why it is still open. Either command can
run first, and repeated runs leave already fixed repairs alone.

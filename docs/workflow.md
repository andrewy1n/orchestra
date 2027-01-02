# Workflow

## Use

In whatever repo you are building:

| Skill | When |
|---|---|
| `align` | Optional conversation; on go, write milestones and thin phase outlines |
| `plan` | Write the blueprint and the initial work items, check them, and stop for review |
| `deliver` | Run `orchestra deliver run` and report the Ready or Draft pull request |
| `close` | After the pull request merges, close the phase from the primary checkout |
| `init` | First time on a repo, or a new effort subject |
| `triage-ideas` | Assign a product area, create an area, set labels, or dismiss open ideas with no area |
| `analyze-sessions` | Propose workflow fixes from past session metrics |
| `maintain` | About every 20 merged pull requests, check the codebase's rules and propose fixes |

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
builds from them with [`orchestra deliver run`](deliver.md#deliver-run), which adds
the phase `## Outcome` and lands the phase branch. Running `deliver`
approves the plan. After `orchestra blueprint check` passes, `plan` runs
`orchestra plan review <phase-slug>` once. The command runs one read-only job
on the active blueprint and prints one JSON object with the verdict (`PASS` or
`NEEDS_WORK`) and the gaps. Each gap has a `cause` from `A` to `E`, the `gap`,
its `evidence` and a `fix`. The command writes no store record and does not touch
the delivery state. Its logs and its `report.json` are in
`orchestra/plan-review/<phase-slug>/` of the common Git directory. The review does not
block `deliver`. `close` runs after the pull request merges. It
refuses an open phase with a missing or invalid `## Outcome`, and it reports the
milestone's later phases and, after the last one, each Exit criterion
as met or unmet.

A milestone phase has `## Requires` and `## Provides`. Use a backticked earlier
phase slug, a colon, and the exact Provides entry for each dependency. Use
`none` for an empty section and run `orchestra plan check-outline <phase-slug>`
after writing it. Earlier phases are done or live in the same effort with a
lower ordinal.

A milestone is one outcome, a phase is one proof and a work item is the context
of one agent. Split work into phases only when the parts can run in parallel, or
when a risky part must be proven first. Parts can run in parallel when they share
no files and no undecided design. Give each phase one major risk and target 1,000
to 3,000 changed lines. A size outside the target is a sign to check the split,
not a reason to split. Start a milestone with a foundation phase when later phases
need shared types, configuration or API.

The optional `## Shape` section of a phase outline records one or more
`- Risk: <text>` lines, one `- Size: <changed lines>` line with a positive whole
number, and one `- Files:` line with backticked touch patterns. `check-outline`
reports shape problems and emits shape warnings as `warning: <id>: <message>`
lines without changing a zero exit code. `blueprint check` and `plan write`
report the same warnings, using the blueprint `### Touchpoints` as the planned
files when a blueprint exists. Keep a warning with a line
``- Keep `<id>`: <reason>`` in `### Local decisions`. `plan write` cannot add or
change `## Shape`.

Blueprint template version 4 adds `### States and failures` inside
`## Contract`. It holds `none`, a list of failures, or Markdown state tables.
A table has at least two columns, a separator row, at least one state row, the
same cell count in each row and no empty cell. Each risky cell starts with
`[risk]` and names its own proof, inside that cell, that `### Proof intent` accepts. A risky cell is for
an interrupted, cancelled, retried, resumed, stale or invalid state that the
phase must handle. Ask which callers see a new error and whether the phase adds
an entry to a protected guard list.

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
`[levels]` configure the checks. Deliver applies the configured merge policy (`[land] merge`, or `[land] milestone` for a `milestone/` base)
after required CI passes. Report the result `deliver run` prints.
Incidental work has no Landing section. A phase body that omits
Landing is not ready for deliver.

A one-shot that fits in one chat and is not an interrupt gets no
records. An interrupt or a chore that may span chats gets
`kind=incidental` on its **own** subject. Subagents must not call
`canon` (single-writer store).

## Plan a settled phase

Use `orchestra plan write <phase-slug>` to plan a settled phase without a
chat session. The phase must be planned, have a Landing section and a valid
outline, and have completed every phase named in Requires. The command runs
read-only jobs in a detached worktree at the Landing base. It checks the
candidate, reviews it once and asks the planner to answer any gaps before
writing the outline, blueprint and work items in one transaction. An existing
valid plan returns `already-planned`. A failed review is recorded in the report.

A stopped run leaves the plan unwritten. The stop reasons are `open-decision`,
`contract-change`, `invalid-answer`, `check-failed`, `job-failed`, `no-runner`, and
`records-changed`. The JSON result gives the report path under
`orchestra/plan-write/<phase-slug>/` in the common Git directory.

`records-changed` means that a record the planner read changed, the base
branch moved, or a record was added that belongs in the prompt: an
architecture record, a standing constraint, or a new phase of the same
milestone. A phase outside the milestone does not stop the plan. A change to
`## Problem`, `## Approach`, `## Outcome` or the lifecycle state of another
phase of the milestone does not stop it. A move of a `milestone/` base branch
does not stop it when the new tip descends from the planned revision, changes
no touchpoint, dependent, proof path or work-item touch, and passes the
blueprint check at the new tip. `deliver milestone` and `deliver queue` then
plan again, at most three times in total.

## Kinds

The plan is a derived view over records. Only the **focused effort**
is written. For delivery-shaped work, only the **current phase** gets a
`blueprint` and `work-item` records.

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
Handoff groups by `effort`. See [Kinds and focus](../orchestra/conductor/briefs/sections/kinds-and-focus.md).

## Parked ideas

A `composer:idea` parks deferred work until it is promoted, answered or dismissed.
An idea needs no kind. Its body starts with `# <title>` and can hold `## Problem`,
`## Success`, `## Question` and `## Answer`. `artifact_pins` lists the exact
`score:artifact` revisions that answer the question. One function derives the stage:

| Stage | Meaning |
| --- | --- |
| `research` | The idea has a question and no pinned research. |
| `ready` | The idea has a problem and a success statement and no open question. |
| `rough` | Any other open idea. |
| `promoted` | The idea names the phase or milestone that carries its work. |
| `answered` | Pinned research answered the question. The idea is dismissed with the reason `answered`. |
| `dismissed` | The idea is closed for another reason. |

```bash
orchestra idea open "<title>" --problem "<text>" --success "<text>"
orchestra idea research <idea-subject> --revision <artifact-revision-id>
orchestra idea answer <idea-subject> --text "<answer>"
orchestra idea promote <idea-subject> --phase <phase-slug>
orchestra idea promote <idea-subject> --milestone <milestone-slug>
orchestra idea dismiss <idea-subject> --reason <reason> [--replaced-by <idea-subject>]
```

`research` replaces the pins of an open idea. `answer` needs a question and at least one
pin, stores `## Answer` and closes the idea. `promote` links a ready idea to one existing
phase or milestone, takes its effort, clears the idea's own area and writes nothing when
it refuses. It names each cause: Problem is missing, Success is missing, the question is
open, the idea is not open, the target is missing, or a target phase that already has a
blueprint cannot take pinned research.

`plan write` reads the origin ideas of a phase, which are the promoted ideas that name the
phase or its milestone. It gives the planner their problem, success statement and question
and the exact content of each pinned revision, and stores the pins in the blueprint and its
contract hash. A newer revision of a pinned artifact is reported and never used.
`orchestra blueprint check` and `deliver start` refuse a blueprint that lacks a pin of an
origin idea when the idea and the phase are no newer than the blueprint. A newer idea or
phase makes the missing pin a notice.

## Repair phases

Use `orchestra repair open` for wrong behavior or a flaky test. Link open
repairs through `score:phase.repairs`. Planning, build and review briefs
include the linked repair evidence. Open other work as an idea with
`orchestra idea open`.

## Skills in this pack

- `align`
- `plan`
- `deliver`
- `close`
- `init`
- `triage-ideas`
- `analyze-sessions`
- `maintain`

Each `SKILL.md` holds the steps of its skill. The shared rules come from
`orchestra workflow brief --skill <name>`. The brief sections live in
`orchestra/conductor/briefs/sections/`.

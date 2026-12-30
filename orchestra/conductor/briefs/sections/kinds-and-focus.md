# Kinds and focus

Shared rules for every orchestra skill. Do not invent extra skills for
bugs, one-offs, or evals.

## Kinds

`kind` is `deliver` | `repair` | `evaluate` | `incidental`. Put it on
`score:effort` and each `work-item`. Missing `kind` means
`deliver`.

| Kind | Unknown | Done | Records |
|---|---|---|---|
| `deliver` | how | change + binary check | work-item + check-run |
| `repair` | why behavior differs | repaired behavior verified | linked repair + check-run |
| `evaluate` | whether it holds / which is better | campaign result | check-run if binary; finding if comparative or inconclusive |
| `incidental` | usually nothing | change landed | none, or one work-item (see below) |

`check-run.method` is `tdd` | `check` | `manual` | `review`. Do not
stuff a metric delta into `check-run.result`. Use `tuner:finding`
(`claim`, `basis`, `invalidated_when`, `needs`). Do not write
`score:acceptance`.

Dispatch derives the executor from wave size, estimates, and project
settings. A written work-item `executor` is an optional `inline` or
`subagent` override. Every task in a wave uses the same executor.
Explicit overrides in one wave must agree.

The phase body includes a `## Landing` section with branch
`phase/{phase}`, worktree
`<repo>/.worktrees/{phase}`, base `main`. `deliver run` handles landing from the
phase worktree. The Landing section names branch, worktree, base and repo
only. `orchestra.toml` `[land]` configures the adapter and `[checks]` and
`[levels]` configure the checks. Deliver applies the configured merge policy (`[land] merge`, or `[land] milestone` for a `milestone/` base)
after required CI passes. Report the result `deliver run` prints.
Incidental work has no Landing section. A phase body that omits
Landing is not ready for deliver.

Open an idea with `orchestra idea open <title>`. An idea needs no kind. Link a
ready idea to its phase or milestone with `orchestra idea promote`. Use
`orchestra repair open` for wrong behavior or a flaky test.

## Focus

A **live** goal is a `score:effort` in lifecycle `active` whose
`payload.status` is not `closed` (missing means open).

### Closing and reopening

`status` (`open` | `closed`) on `score:effort` says whether an effort
is live. It is a payload field, not the lifecycle. Closing and
reopening `supersede` the effort's goal with the new `status`;
`supersede` merges the payload, so the other fields carry over. Do not
write `score:position`.

- **Close** only when the user says no more phases follow. Ask when an
  effort's last phase is done. An effort whose phases and tasks are all
  done is "finished" on the dashboard, but it stays open until the user
  closes it.
- **Reopen** when work returns to a closed effort: supersede its goal
  with `status: open`, then add the phase. Never create a second goal
  with a closed effort's subject.

Closed goals do not show in views. Find them with:

```bash
canon list --type score:effort --state active --where payload.status=closed

canon supersede --type score:effort --id <goal-id> \
  --expected-revision <revision> --payload '{"status":"open"}'
```

Focus is a **subject string**, not a record. Name it from the user, or
from the only live `score:effort` subject. Then:

- Read `orchestra handoff --effort {effort}` and the focus's phases in
  `orchestra view plan --effort {effort}`.
- Ignore other live goals. Do not supersede a `score:effort` that
  belongs to another effort.
- Task-scoped records (`work-item`, `check-run`, `finding`,
  `execution-report`) use `subject` = task slug and `payload.effort` =
  focus. Skills write no `assignment`; the `in_progress` work-item
  update carries `assignee` and `write_root`.
- A goal uses `subject` = focus. Phase progress is derived from
  work-item states. Do not write `score:position` or
  `score:continuity-question`.

An effort is a product area or objective, not one ask. New work in
an area a live goal already covers is a new phase of that effort. A
new effort is a new subject only when no live goal covers the area.
Create its goal. Leave the others active. Do not write `score:position`.

Hierarchy inside an effort:

- **milestone** (`score:milestone`) — optional time-bounded outcome
  that groups phases (e.g. cutover, harden). Payload: `title`,
  `ordinal`, `effort`. Not a focus subject; focus stays the effort.
- **phase** (`score:phase`) — one align → deliver → close
  sequence. `align` and `plan` are optional. Optional payload `milestone` references a milestone subject.
  Phase `ordinal` is effort-scoped (not reset per milestone).

Skills stay phase-scoped. A milestone is a grouping and done-gate for
its phases, not a second chat focus.

## Incidental

- Fits this chat and is not an interrupt of another live effort: **no
  records**. Do the work in this session.
- May span chats, or it interrupts a live phase: one `work-item`,
  `kind=incidental`, `phase=""` (no phase record exists
  for incidental work; canon checks a non-empty `phase` against
  real `score:phase` subjects and skips an empty string), `effort` = a **new** subject (not the interrupted effort).
  Work-item `subject` may equal that effort slug when there is only one
  task. Do not write `score:acceptance`. Do not supersede the main goal.

## Needs-you and human gate clears

The dashboard derives each Needs-you item from records and pull request
state. No session clears a Needs-you item. The item leaves when its
source changes.

A human gate is not a Needs-you item. `orchestra handoff` lists the
gates. A session can clear `needs-human` and `unsigned-check`.
`blocking-question` and `open-question` name a retired
`score:continuity-question`.
Do not create or update that type. When the user settles a clearable
kind, the parent session clears that source with `canon` at the event.
Do not keep a separate dismiss cache.

| Kind | Source | Clear at the event |
|---|---|---|
| `needs-human` | active `tuner:finding` with `needs` `human` | `update` with `needs` `none` |
| `unsigned-check` | latest `method=manual` `tuner:check-run` with empty `signed_by` | `correct` setting `signed_by` |

```bash
canon update --type tuner:finding --id <finding-id> \
  --expected-revision <revision> \
  --payload '{"needs":"none"}'

canon correct --type tuner:check-run --id <check-run-id> \
  --payload '{"signed_by":"<signer>"}'
```

Findings advertise a supersedes relationship but have no superseded
lifecycle state, so clear with `update`. Use the signer name that the
user gives. Ask for it if you do not know it. To keep the user's reason,
add `resolution_note` to a finding.

## Writing rules

- **Capture at the event.** Write the record when the decision,
  observation, or commitment happens. Do not batch writes for session
  end or write them from memory.
- **One writer per store.** Only the parent session calls `canon` in
  any form that writes. Subagents return evidence in their response
  text and never call `canon` or edit `.canon/`. This holds for
  every executor mode, including a read-only one: that mode names what
  an executor may read, it does not make the store multi-writer.
- **Views are derived.** Records are the authority. Render views with
  `orchestra handoff`, `orchestra view plan|status|verification`, and
  `orchestra brief <work-item>`. They print to stdout and write no
  files. A view may lag a record; read the record before you act on a
  claim.
- **Validate before finishing.** Run `canon validate` and fix every
  error. The Stop hook runs the same check and blocks on new errors.
- **Follow the lifecycle.** `supersede` a `current` record (new id);
  never `update` it to `superseded`. Event records stay `recorded`;
  `correct` writes a successor. A stale `--expected-revision` is a
  rejected write: re-read, then retry. Never hand-edit a record file.
- **Read by relevance.** Route by focus, then phase. Never bulk-read
  the store.

---
name: engage
description: >-
  Classifies a software-engineering ask as deliver, repair, evaluate,
  or incidental, names the focus subject, and hands off to init,
  spec, tasks, execute, or verify. The ask may
  name a triaged `composer:idea` subject. Use when the user has work
  but has not named a phase skill, when the work is a bug, one-off,
  integration test, or metric comparison.
---

# Engage

Thin router. Classify, name focus, stop. Get the
shared rules with `orchestra workflow brief --skill engage`. If `orchestra` is
not on PATH, stop and tell the user to install orchestra.

Do not plan, implement, or verify in this skill.

## Steps

1. If the handoff was not injected and `.canon/` exists, run
   `orchestra handoff`. Read it. List live goal subjects with their
   goal text and phases.
2. Classify the ask (first match):

   | The text is about… | kind |
   |---|---|
   | Something broken, a bug, a repro, a crash | `repair` |
   | The job is a campaign, integration suite, bake-off, or metric comparison | `evaluate` |
   | Already-planned work, “run the phase”, “continue tasks” | keep existing kind; go to step 7 |
   | “Show this is done”, tests were run | keep existing kind; go to step 7 |
   | A small chore, typo, or unrelated change | `incidental` |
   | A specified feature, phase, or known change | `deliver` |

   If two rows fit, ask the user to pick.
3. Name **focus** (effort slug). When the ask names an open
   `composer:idea`, skip this step and use step 4. An effort is a
   product area or objective; one ask is usually one phase inside it.
   Compare the ask with each live goal's text:

   - A live goal covers the same area → reuse its subject, even when
     the kind differs (`kind` lives on each work-item). If no phase
     covers the ask, it becomes a **new phase** of that effort.
   - Several goals fit, or the fit is unclear → list the candidates
     and ask the user.
   - A **closed** goal covers the area → reopen it (kinds-and-focus,
     Closing and reopening) and reuse its subject; the ask is a new
     phase there.
   - No live or closed goal covers the area → pick a new slug
     (`login-500`, `p95-compare`).
   - `incidental` with records → always a new slug (see
     kinds-and-focus).

   Do not rename another effort’s subject to steal its goal.

   After focus is named, list open **human-dismissible** Needs-you
   items for that effort (open `continuity-question`s, `finding`s with
   `needs` `human`, unsigned manual `check-run`s with empty
   `signed_by`). Read them from the `## <focus>` handoff section
   (Needs Human, Unsigned Manual Check, and open questions). Remind
   yourself to clear each one when the user settles it (kinds-and-focus,
   Needs-you clears). Do not refuse to route solely because those items
   are open — list and remind, then continue routing.

   Also list open `composer:idea` records for this focus
   (`payload.status=open`, `payload.effort` set). Show them; do not
   treat them as Needs-you.

```bash
canon list --type composer:idea \
  --where payload.effort=<focus> --where payload.status=open --state active
```

   - **Park** — user defers work for later. Propose a kind
     (`deliver`, `repair`, or `evaluate`) and ask the user to confirm
     it. Then create an idea (parent writer) with `effort`, `status`
     `open`, the confirmed `kind`, and optional `source`. Run
     `orchestra idea --kind <kind> "<title>"` or write the payload with `kind`.
   - **Start** — user starts a parked item: treat the ask as naming
     that idea's subject; go to step 4. Promotion to `promoted`
     happens in `init` or `spec`, not here.
   - **Dismiss** — user drops a parked item. Ask for a reason:
     `duplicate`, `done-elsewhere`, `obsolete`, `wont-do`, or
     `superseded`. For `duplicate` and `superseded`, also ask for
     `replaced_by`, the subject of the replacing idea. Never offer
     `unrecorded`. Supersede to `dismissed` with `dismissed_reason`.

```bash
canon create --type composer:idea \
  --subject "<item-slug>" \
  --payload '{"effort":"<effort-slug>","status":"open","kind":"<kind>","source":"<optional>"}' \
  --body "<parked description>"

canon supersede --type composer:idea --id <id> \
  --expected-revision <revision> \
  --payload '{"status":"dismissed","dismissed_reason":"<reason>","replaced_by":"<optional>","effort":"<effort-slug>"}'
```

4. Idea input. When the ask names the subject of an open
   `composer:idea`, or the user asks to start from an idea, use this
   path. Use the idea for **focus** instead of step 3.

   - When no idea subject is named, run `orchestra view roadmap`.
     List the open ideas grouped by area. Ask the user to pick one.
   - Read the idea:

```bash
canon list --type composer:idea \
  --subject <idea-subject> --exact-subject --state active --full
```

   - When `payload.status` is not `open`, say so and stop.
   - When the idea has `payload.effort`, set **focus** to that
     effort. The ask is a new phase of that effort; hand off with
     `spec` and `phase: new` when records apply.
   - When the idea has no effort, route to `init` for a new effort.
     Propose a focus slug from the idea subject. Ask the user to
     confirm.
   - When the idea's effort is closed, reopen it first
     (kinds-and-focus, Closing and reopening).
   - Set `idea: <idea-subject>` on the routing line.
   - The idea path always routes through `spec` with
     `phase: new`, or through `init`. Do not skip them and do not send
     the idea to `tasks` or the incidental shortcut, because
     `spec` and `init` promote the idea.
   - Engage writes nothing on this path. The idea stays `open` until
     `init` or `spec` promotes it. When the user stops before
     an effort or phase exists, the idea stays `open`.

   When this step does not apply, set `idea` to `none` on the routing
   line.

5. Area. For a **new** effort, ask the user which area it belongs to
   and set `area: <slug>` on the routing line. Do not run
   `orchestra place` here; `init` runs it after it creates the
   effort. Skip this step for an existing effort and set `area` to
   `none`.
6. Records?

   - `incidental` + fits this chat + not interrupting another live
     phase → **no records**. Tell the user to do it in this chat.
     Stop.
   - `incidental` + may span chats or interrupts a live phase → records
     on the **new** focus subject. Next: `tasks`.
   - `deliver` / `repair` / `evaluate` and no store or no goal for
     this focus → `init` (new subject), then `spec`, then
     `tasks`.
   - Existing effort and no phase covers the ask → `spec`
     with `phase: new`, then `tasks`.
   - Tasks for this focus already exist → `execute` or
     `verify` if they only need a done-check.
   - Otherwise → `spec` if the phase has no decisions yet,
     else `tasks`.

   Skip `spec` (go straight to `tasks`) when the user
   already fixed the approach in this ask, or for `incidental`.

   For `repair`, when the fault traces to a completed phase, write a
   `conductor:repair-link` record. Set `fix` to the fix, `cause` to
   one of `spec-gap`, `verification-miss`, or `requirement-change`,
   and `phase` to the completed phase. When no phase owns the fault,
   set `cause` to `no-phase` and omit `phase`. Set `work_item` when a
   work-item carries the fix.
7. Show the routing line, then follow that skill with focus and kind
   in context:

   ```
   kind: <kind>
   focus: <effort-slug> (existing | new)
   phase: <phase-slug> | new | none
   idea: <subject> | none
   area: <slug> | none
   records: yes | no
   next: <skill or "this chat">
   ```

## Do not

- Spawn subagents
- Supersede another subject’s goal or position
- Write work-items here
- Promote an idea from engage
- Add a fifth kind

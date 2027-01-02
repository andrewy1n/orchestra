---
name: align
description: >-
  Optional conversation that grills a change against the current code.
  When the user says go, writes score:milestone records and thin
  score:phase outlines. Use before deliver when the approach is unsettled.
---

# Align

Optional and conversational. Grill the change against the current code.
Write no Canon records until the user says go. Get the shared rules with
`orchestra workflow brief --skill align`. If `orchestra` is not on PATH,
stop and tell the user to install orchestra.

`init` creates the effort when none exists. `plan` may write the plan of a
settled phase for review. `deliver` builds it. `close` runs after the pull
request merges.

## Steps

1. If the user is only talking, write nothing. Follow ensure-store when
   a store is needed. If cwd is not git, say so and stop.
2. Name focus from the user, an open idea, or the only live effort.
   When no effort exists, point at `init` and stop until the user wants
   that effort. When the focus is an open idea, read it with
   `canon list --type composer:idea --subject <idea-subject> --exact-subject --state active --full`.
   An idea that has a `## Question` and no pinned research waits for
   research. Stop and say so.
3. Grill against the current code. Name the domain probes that apply:

   - `ui`
   - `api-data`
   - `guard-security`
   - `refactor`

   Ask for a prototype or a diagram when the change is visual. Ask which
   callers see a new error and whether the phase adds an entry to a
   protected guard list.
4. End with one readiness message: settled decisions, artifacts, and
   assumptions. Before the user says go, show the phase graph and the
   longest chain of phases. Stop there until the user says go.
5. On go, write `score:milestone` when phases share an outcome, then
   thin `score:phase` outlines. A milestone is one outcome, a phase is
   one proof and a work item is the context of one agent. Give each
   phase one major risk and a `## Shape` section with one `- Risk:`
   line, a `- Size:` target of 1,000 to 3,000 changed lines, and a
   `- Files:` line. Split work into phases only when the parts can run in
   parallel, or when a risky part must be proven first. A size outside the
   target is not a reason to split. Start a milestone with a foundation
   phase when later phases need shared types, configuration or API.
   Skip milestones when every phase stands alone. Do not write
   `score:specification`, `score:design`,
   `score:acceptance`, `score:step-review`, `score:decision`,
   `score:continuity-question`, `score:position`, or `score:run`.

```bash
canon create --type score:milestone \
  --subject "<milestone-slug>" \
  --payload '{"title":"<milestone title>","ordinal":1,"effort":"<effort-slug>"}' \
  --body-file "<milestone-body.md>"
```

   `<milestone-body.md>` uses the milestone template in
   `orchestra workflow brief --skill align`.

```bash
canon create --type score:phase \
  --subject "<phase-slug>" \
  --payload '{"title":"<phase title>","ordinal":1,"effort":"<effort-slug>","milestone":"<milestone-slug>"}' \
  --body-file "<phase-body.md>"
```

   Omit `milestone` when the phase is ungrouped. `<phase-body.md>` uses
   the phase outline in `orchestra workflow brief --skill align`. Keep
   each section short. Include `## Requires` and `## Provides` in each
   milestone phase and write `none` for an empty section. Name each
   dependency as a backticked earlier phase slug, a colon, and its exact
   Provides entry. Run `orchestra plan check-outline <phase-slug>` after
   writing each milestone phase and fix every problem. A later `plan`
   or `deliver` run fills the blueprint.
   The same brief shows the phase artifact headings. When the discussion
   is long, the parent session publishes that body:

```bash
orchestra artifact publish <phase-slug>-design <phase-artifact.md>
```

6. When the focus is an idea, write its missing `## Problem` and
   `## Success` text with the user before you promote it. Replace the body
   and keep the `# <title>` line, the other sections and the `## Question`:

```bash
canon supersede --type composer:idea --id <id> \
  --expected-revision <revision> \
  --body-file "<idea-body.md>"
```

   After the milestone or the phase exists, link the idea to it. The command
   names each cause when the idea is not ready:

```bash
orchestra idea promote <idea-subject> --phase <phase-slug>
orchestra idea promote <idea-subject> --milestone <milestone-slug>
```

7. Hand the settled phase to `deliver`, or to `plan` when the user wants to
   read the plan first.

## Do not

- Write a Canon record before the user says go
- Write specification, design, acceptance, step-review, decision,
  continuity-question, position, or run records
- Start `deliver` before go
- Spawn subagents that call `canon`

For a repair phase, link the open repair slugs in `score:phase.repairs` and read each linked repair.

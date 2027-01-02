---
name: plan
description: >-
  Required step before deliver. Writes the score:blueprint and the initial
  score:work-item records for one phase, checks them, and stops for review.
  Use when the user wants to read the plan before the build.
---

# Plan

Plan one settled phase, then stop. Get the shared rules and the templates
with `orchestra workflow brief --skill plan`. If `orchestra` is not on
PATH, stop and tell the user to install orchestra. `align` settles the
phase. `deliver` builds it. `close` runs after the merge.

## Steps

1. Read what the phase depends on. Read the `## Outcome` of each earlier
   phase in the milestone. Read the code that the phase changes.

```bash
canon list --type score:phase --subject "<phase-slug>" --exact-subject --full
canon list --type score:milestone --subject "<milestone-slug>" --exact-subject --full
canon list --type score:phase --where payload.milestone=<milestone-slug> --full
canon list --type composer:component --state active --full
canon list --type composer:interface --state active --full
canon list --type composer:architecture-decision --state active --full
canon list --type score:standing-constraint --state active --full
canon list --type score:blueprint --where payload.phase=<phase-slug> --state active --full
canon list --type composer:idea --where payload.status=promoted --state active --full
```

   Keep the promoted ideas whose `phase` is the phase or whose `milestone`
   is its milestone. Plan from the `## Problem`, `## Success` and
   `## Question` of each origin idea and from the exact content of each
   revision in its `artifact_pins`. Pin the same revisions in the blueprint
   `artifact_pins`. `orchestra blueprint check` names a missing pin and
   reports a newer revision, which the plan does not use.

2. When the phase outline no longer matches the code or an earlier Outcome,
   supersede it. Keep its `## Landing` section. When it has no Landing
   section, use `align` to add one.

```bash
canon supersede --type score:phase --id <phase-id> \
  --expected-revision <revision> --body-file "<phase-body.md>"
```

3. Write the blueprint body with `orchestra plan scaffold <phase-slug>`.
   For a first plan, use the latest `template_version` in the template.
   For a narrow replan, keep the active blueprint's version and change only
   the affected parts. When the user
   asks for a full replan to move versions, pass `--full-replan` to scaffold
   and set `template_version` to the latest in the supersede. Follow the generated
   blueprint template in `orchestra workflow brief --skill plan`.
   Version 3 requires `### Demonstrations` inside `## Contract`. Write `none` when
   the phase shows nothing to observe. With `[review.tour]` and a touchpoint in the
   scope of `review.visual.check`, write 1 to 6 UI scenarios (``- UI `id`: <screen
   change>``, with `new` after `UI` for a new screen) or `none: <reason>`. UI
   scenarios need `[review.tour]`. For behavior outside a UI, write one
   ``- Probe: `path.py` `` line and 1 to 20 ``- `id`: <result>`` lines.
   Versions 2 and 3 use nested contract and proof lines, `edit` and `new`
   touchpoints, `### Dependents`, and `none` under `### Open questions`. Each proof
   names a test file matching `[verification] test_paths` (default `tests/**/*.py`, optional `::node`), a check ID from `[checks]`, or a backticked command whose program a configured check uses; `On-violation` proof is optional when requirement says `On-violation: none`.
   Decide the work items before you create the blueprint. Start with one for the
   whole phase. Split it only for a reason that the template allows, and write
   that reason in `### Local decisions`.
   The parent session publishes each planning artifact, including images.
   Link a revision after the effort or phase exists. Revise with
   `--supersede`. Pin the approved revision IDs in `artifact_pins` and pass
   each one with `--artifact-id`. A later publication leaves those pins
   valid. Read-only agents retrieve exact bytes with
   `orchestra artifact export --id <revision-id>`. Planning writes the
   store only.

```bash
orchestra artifact publish <subject> <file>
orchestra artifact associate <revision-id> --effort <effort-slug> --phase <phase-slug>
orchestra artifact publish <subject> <file> --supersede <revision-id>
orchestra artifact list
orchestra artifact history <subject>
orchestra artifact export --id <revision-id> --output <file>
orchestra blueprint-hash <blueprint-body.md> --artifact-id <revision-id>
canon create --type score:blueprint \
  --subject "<phase-slug>" \
  --payload '{"phase":"<phase-slug>","effort":"<effort-slug>","domain":"general","requirements":["R1"],"artifact_pins":["<revision-id>"],"template_version":3,"contract_sha256":"sha256:<hex>"}' \
  --body-file "<blueprint-body.md>"
```

   When the phase already has an active blueprint, do not create a second
   one. Supersede it only when the user asks for a change.

```bash
canon supersede --type score:blueprint --id <blueprint-id> \
  --expected-revision <revision> \
  --payload '{"requirements":["R1"],"contract_sha256":"sha256:<hex>"}' \
  --body-file "<blueprint-body.md>"
```

4. Create the initial `score:work-item` records only. For version 2, list each
   item's paths from `### Touchpoints` in `touches`, writing a directory
   touchpoint such as `src/pkg/` as `src/pkg/**`. Order items with
   overlapping paths using `depends_on`. `<work-item-body.md>` uses the work-item
   headings in `orchestra workflow brief --skill plan`.

```bash
canon create --type score:work-item \
  --subject "<item-slug>" \
  --payload '{"title":"<title>","assignee":"agent","effort":"<effort-slug>","phase":"<phase-slug>","requirements":["R1"],"touches":["<repo-relative-path>"],"depends_on":[]}' \
  --body-file "<work-item-body.md>"
```

   To change a work item after review, update it.

```bash
canon update --type score:work-item --id <work-item-id> \
  --expected-revision <revision> --payload '{"depends_on":["<item-slug>"]}'
```

5. Check the plan. Fix each problem that the check names and run it again.

```bash
orchestra blueprint check --phase <phase-slug>
```

6. After the check passes, run the plan review once. It runs one read-only
   job and prints the gaps as JSON with the verdict `PASS` or `NEEDS_WORK`.
   Correct each gap that the code or a record proves, and run
   `orchestra blueprint check --phase <phase-slug>` again. Do not correct a gap
   that has no such proof. The review does not block `deliver`. When the review
   run fails, report the failure in the summary and go on. The plan does not stop.

```bash
orchestra plan review <phase-slug>
```

7. Print a review summary and stop: requirements, non-goals, work items in
   dependency order, the reason for each split, local decisions, risks and open
   questions. List the review gaps that you did not correct. Tell the user that
   running `deliver` approves the plan.

## Do not

- Build, start a wave, or open a pull request
- Create `fix-*` or `verify-*` work items
- Create acceptances or step-reviews
- Write a second blueprint for the phase
- Spawn subagents that call `canon`

For a repair phase, link the open repair slugs in `score:phase.repairs` and read each linked repair.

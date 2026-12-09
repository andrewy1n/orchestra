---
name: deliver
description: >-
  Compiles one score:blueprint just in time, creates the initial
  score:work-item records, builds them in waves, verifies, repairs, and
  lands a pull request. No mid-execution human approval.
---

# Deliver

Build a settled phase. Get the shared rules and the templates with
`orchestra workflow brief --skill deliver`. If `orchestra` is not on
PATH, stop and tell the user to install orchestra. Zero mid-execution human approvals.
`align` settles the phase. `plan` may write its plan first. `close` runs after merge.

## Steps

1. The phase body needs the `## Landing` section that `align` shows. Use
   `align` to add it when it is missing. Then create the phase worktree from
   the primary checkout, unless `plan` already created it:

```bash
git worktree add -b phase/<phase-slug> .worktrees/<phase-slug> main
```

2. Look for an active blueprint. When one exists, build from it and its work
   items, and go to the check in step 3. Do not write a second blueprint.

```bash
canon list --type score:blueprint --where payload.phase=<phase-slug> --state active --full
```

   Else read the milestone, the `## Outcome` of each earlier phase in it, the architecture
   records and the code. Write the blueprint body from the template in the brief. Pinned files
   go under `.orchestra/artifacts/<phase-slug>/` in the phase worktree. Commit them before
   `wave start`. Name each one in the `artifacts` payload field and pass it with `--artifact`.

```bash
canon list --type score:milestone --subject "<milestone-slug>" --exact-subject --full
canon list --type score:phase --where payload.milestone=<milestone-slug> --full
canon list --type composer:component --state active --full
canon list --type composer:interface --state active --full
canon list --type composer:architecture-decision --state active --full
canon list --type score:standing-constraint --state active --full
orchestra blueprint-hash <blueprint-body.md> --cwd <phase-worktree>
canon create --type score:blueprint \
  --subject "<phase-slug>" \
  --payload '{"phase":"<phase-slug>","effort":"<effort-slug>","domain":"general","requirements":["R1"],"contract_sha256":"sha256:<hex>"}' \
  --body-file "<blueprint-body.md>"
```

3. When the phase has no work items, create the initial `score:work-item` records only.
   Do not create `fix-*` or `verify-*` work items, acceptances, or step-reviews.
   Order them with `depends_on`.

```bash
canon create --type score:work-item \
  --subject "<item-slug>" \
  --payload '{"title":"<title>","assignee":"agent","effort":"<effort-slug>","phase":"<phase-slug>","requirements":["R1"],"depends_on":[]}' \
  --body "## Description

<what to build>

## Approach

<how to build it>"
```

   Check the plan before the first wave. Fix each problem that it names.

```bash
orchestra blueprint check --phase <phase-slug> --cwd <phase-worktree>
```

4. Build in waves. `wave start` prints one `write_root` for each task. Build
   each task there. Write its evidence file in the shape that
   `orchestra task land --schema` prints. `task land` commits the task, runs
   the `task-close` checks and closes it. Fix a refused task and land it
   again. Repeat until every work item is done.

```bash
orchestra wave start <phase-slug> --json
orchestra task land <item-slug> --evidence <evidence-file>
orchestra wave end <phase-slug>
```

   When `wave end` reports a conflict, edit the files in the phase worktree,
   `git add` them, and run `orchestra wave resolve <phase-slug> <item-slug>`.

5. Run phase-verify from the phase worktree.

```bash
orchestra levels start --trigger phase-verify --phase <phase-slug> --cwd <phase-worktree>
orchestra levels poll --run-id "<run-id>" --cwd <phase-worktree>
orchestra levels collect --run-id "<run-id>" --phase <phase-slug> --effort <effort-slug> --cwd <phase-worktree>
```

| Exit code of `orchestra levels poll` | Action |
| --- | --- |
| 0 | Collect. |
| 3 | Poll again. |
| other | Stop and ask. |

| Exit code of `orchestra levels collect` | Action |
| --- | --- |
| 0 | Continue. |
| 1 | Repair failed checks. |
| other | Stop and ask. |

6. Run the independent reviewer on the review brief. Use the `reviewer`
   agent, or the reviewer prompt in the skill brief. The reviewer writes no
   store records. Save its output to a file and record it:

```bash
orchestra review-brief --phase <phase-slug> --base main --phase-head <phase-head> --cwd <phase-worktree>
orchestra levels record --check review --trigger phase-verify --phase <phase-slug> --effort <effort-slug> --input <review-file> --cwd <phase-worktree>
orchestra gate <phase-slug> --cwd <phase-worktree>
```

7. Repair failed checks and blocking findings. The failures file is a JSON
   list of objects with `fingerprint`, `summary` and `files`.

```bash
orchestra repair plan --phase <phase-slug> --failures-file <failures-file>
orchestra repair start --phase <phase-slug> --failures-file <failures-file> --json
orchestra repair-brief --phase <phase-slug> --lane <lane> --failures-file <failures-file> --cwd <phase-worktree>
orchestra repair end --phase <phase-slug> --round <n> --base-revision <sha> --lane <lane> --fingerprint <fingerprint> --addressed <fingerprint>
```

   Commit each lane in its `write_root` before `repair end`. Repeat
   `--lane`, `--fingerprint` and `--addressed` for each one. Then run steps
   5 and 6 again at the new head.

8. Record the Outcome. Keep the sections of the phase body and add
   `## Outcome` in the shape that the brief gives.

```bash
canon list --type score:phase --subject "<phase-slug>" --exact-subject --full
canon supersede --type score:phase --id <phase-id> \
  --expected-revision <revision> --body-file "<phase-body.md>"
```

9. Land from the phase worktree. `land` builds the proof packet. A contract
   contradiction or a repair circuit breaker opens a Draft PR. Otherwise
   open a Ready PR.

```bash
orchestra land --phase <phase-slug> --cwd <phase-worktree>
orchestra land --phase <phase-slug> --draft --cwd <phase-worktree> --blocker-summary "<blocker>"
```

## Do not

- Ask for a human approval during execution
- Create `fix-*` or `verify-*` work items
- Create acceptances or step-reviews
- Write a second blueprint for the phase
- Set a work item to `done` by hand
- Merge the pull request

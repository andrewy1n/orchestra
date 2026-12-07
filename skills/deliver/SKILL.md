---
name: deliver
description: >-
  Compiles one score:blueprint just in time, creates the initial
  score:work-item records, builds them in waves, verifies, repairs, and
  lands a pull request. No mid-execution human approval.
---

# Deliver

Build a settled phase. Get the shared rules with
`orchestra workflow brief --skill deliver`. If `orchestra` is not on
PATH, stop and tell the user to install orchestra. Zero mid-execution human approvals.
`align` settles the phase. `close` runs after merge.

## Steps

1. The phase body needs the `## Landing` section that `align` shows. Use
   `align` to add it when it is missing. Then create the phase worktree from
   the primary checkout:

```bash
git worktree add -b phase/<phase-slug> .worktrees/<phase-slug> main
```

2. Write the blueprint body with `## Contract` and `## Implementation Plan`:

```markdown
## Contract

- **R1:** <requirement>

## Implementation Plan

<how the work lands>
```

   Pinned files go under `.orchestra/artifacts/<phase-slug>/` in the phase
   worktree. Commit them before `wave start`. Name each one in the
   `artifacts` payload field and pass it with `--artifact`.

   To change architecture records at `close`, add `## Architecture Updates`.
   Its content is `none` or a JSON list. Each object has `op` (`create` or
   `supersede`), `type`, `subject`, `payload` and `body`. `type` is
   `composer:component`, `composer:interface`,
   `composer:architecture-decision` or `score:standing-constraint`.
   `domain` is `ui`, `api-data`, `guard-security`, `refactor`, or `general`.

```bash
orchestra blueprint-hash <blueprint-body.md> --cwd <phase-worktree>
canon create --type score:blueprint \
  --subject "<phase-slug>" \
  --payload '{"phase":"<phase-slug>","effort":"<effort-slug>","domain":"general","requirements":["R1"],"protected_paths":["<path>"],"contract_sha256":"sha256:<hex>"}' \
  --body-file "<blueprint-body.md>"
```

3. Create the initial `score:work-item` records only. Do not create
   `fix-*` or `verify-*` work items, acceptances, or step-reviews. Order
   them with `depends_on`.

```bash
canon create --type score:work-item \
  --subject "<item-slug>" \
  --payload '{"title":"<title>","assignee":"agent","effort":"<effort-slug>","phase":"<phase-slug>","requirements":["R1"]}' \
  --body "## Description

<what to build>"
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

5. Run phase-verify from the phase worktree. `poll` exits 3 while the run
   continues. `collect` exits 1 while the review is pending or when a
   blocking check fails.

```bash
orchestra levels start --trigger phase-verify --phase <phase-slug> --cwd <phase-worktree>
orchestra levels poll --run-id "<run-id>" --cwd <phase-worktree>
orchestra levels collect --run-id "<run-id>" --phase <phase-slug> --effort <effort-slug> --cwd <phase-worktree>
```

6. Run the independent reviewer on the review brief. Use the `reviewer`
   agent, or the reviewer prompt in the skill brief. The reviewer writes no
   store records. Save its output to a file and record it:

```bash
orchestra review-brief --phase <phase-slug> --base main --phase-head <phase-head>
orchestra levels record --check review --trigger phase-verify --phase <phase-slug> --effort <effort-slug> --input <review-file> --cwd <phase-worktree>
orchestra gate <phase-slug> --cwd <phase-worktree>
```

7. Repair failed checks and blocking findings. The failures file is a JSON
   list of objects with `fingerprint`, `summary` and `files`.

```bash
orchestra repair plan --phase <phase-slug> --failures-file <failures-file>
orchestra repair start --phase <phase-slug> --failures-file <failures-file> --json
orchestra repair-brief --phase <phase-slug> --lane <lane> --failures-file <failures-file>
orchestra repair end --phase <phase-slug> --round <n> --base-revision <sha> --lane <lane> --fingerprint <fingerprint> --addressed <fingerprint>
```

   Commit each lane in its `write_root` before `repair end`. Repeat
   `--lane`, `--fingerprint` and `--addressed` for each one. Then run steps
   5 and 6 again at the new head.

8. Land from the phase worktree. `land` builds the proof packet. A contract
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

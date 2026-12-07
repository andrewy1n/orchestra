---
name: deliver
description: >-
  Compiles one score:blueprint just in time, creates the initial
  score:work-item records, builds in the phase worktree, verifies,
  repairs, and lands a pull request. No mid-execution human approval.
---

# Deliver

Build a settled phase. Get the shared rules with
`orchestra workflow brief --skill deliver`. If `orchestra` is not on
PATH, stop and tell the user to install orchestra. Zero mid-execution human approvals.
`align` settles the phase. `close` runs after merge.

## Steps

1. Work in the phase worktree `<repo>/.worktrees/<phase-slug>` on
   branch `phase/<phase-slug>`.
2. Compile one `score:blueprint` just in time. The body has
   `## Contract` and `## Implementation Plan`. Set `contract_sha256`
   with `compute_contract_sha256` in
   `orchestra/score/planning/blueprint.py` over the Contract section.
   Payload: `contract_sha256`, `requirements`, `domain`, `phase`,
   `effort`, and `protected_paths`. `domain` is `ui`, `api-data`,
   `guard-security`, `refactor`, or `general`.

```bash
canon create --type score:blueprint \
  --subject "<phase-slug>" \
  --payload '{"phase":"<phase-slug>","effort":"<effort-slug>","domain":"general","requirements":["R1"],"protected_paths":["<path>"],"contract_sha256":"sha256:<hex>"}' \
  --body-file "<blueprint-body.md>"
```

   `<blueprint-body.md>`:

```markdown
## Contract

- **R1:** <requirement>

## Implementation Plan

<how the work lands>
```

3. Create the initial `score:work-item` records only. Do not create
   `fix-*` or `verify-*` work items, acceptances, or step-reviews.

```bash
canon create --type score:work-item \
  --subject "<item-slug>" \
  --payload '{"title":"<title>","assignee":"agent","effort":"<effort-slug>","phase":"<phase-slug>","requirements":["R1"]}' \
  --body "## Description

<what to build>"
```

4. Build those work items in the phase worktree.
5. Run phase-verify from that worktree:

```bash
orchestra levels start --trigger phase-verify --phase <phase-slug> --cwd <phase-worktree>
orchestra levels poll --run-id "<run-id>" --cwd <phase-worktree>
orchestra levels collect --run-id "<run-id>" --phase <phase-slug> --effort <effort-slug> --cwd <phase-worktree>
```

6. Run the independent reviewer. The reviewer writes no store records.

```bash
orchestra review-brief --phase <phase-slug> --base main --phase-head <phase-head>
```

7. For parallel repair, run `orchestra repair plan`, `orchestra repair start`,
   and `orchestra repair end` for the phase.
8. Land from the phase worktree. A contract contradiction or a repair
   circuit breaker opens a Draft PR. Otherwise open a Ready PR.

```bash
orchestra land --phase <phase-slug> --cwd <phase-worktree>
orchestra land --phase <phase-slug> --draft --cwd <phase-worktree>
```

## Do not

- Ask for a human approval during execution
- Create `fix-*` or `verify-*` work items
- Create acceptances or step-reviews
- Write a second blueprint for the phase
- Merge the pull request

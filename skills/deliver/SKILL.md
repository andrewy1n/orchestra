---
name: deliver
description: >-
  Runs `orchestra deliver run` on one planned phase and reports the Ready or
  Draft pull request. The command builds the waves, verifies, reviews, repairs
  and lands with no mid-execution human approval. `plan` writes the blueprint
  first.
---

# Deliver

Build a planned phase with one command. Get the shared rules with
`orchestra workflow brief --skill deliver`. If `orchestra` is not on
PATH, stop and tell the user to install orchestra. Zero mid-execution human approvals.
`align` settles the phase. `plan` writes its blueprint and work items. `close` runs after merge.

## Steps

1. Run the command from the primary checkout. A run can take hours, so run it in the background. Its progress lines go to stderr.

```bash
orchestra deliver run <phase-slug>
```

2. When it finishes, report the pull request URL and whether it is Ready or Draft. Report the blocker with a Draft pull request. When the output names an error, fix what it names, then run the command again.

A second run reads the store and git and continues from the first unfinished step. When the command refuses a phase with no blueprint or no work item, tell the user to run `plan`. When the phase body has no `## Landing` section, use `align`.

## Do not

- Ask for a human approval during execution
- Build, verify or land by hand while `deliver run` works
- Write the store while `deliver run` works
- Write a second blueprint for the phase
- Set a work item to `done` by hand
- Merge the pull request

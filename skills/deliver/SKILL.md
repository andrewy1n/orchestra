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

2. Wait for it to end. Then report the result, the pull request URL and the blocker from its output.

| Exit code of `orchestra deliver run` | Action |
| --- | --- |
| 0 | Report the Ready pull request. |
| 1 | Report the Draft pull request and its blocker. |
| other | Report the error. Fix what it names, then run the command again. |

A second run continues from the first unfinished step. When the command
refuses a phase with no blueprint or no work item, tell the user to run
`plan`. When the phase body has no `## Landing` section, use `align`.

Use the manual recovery steps in the brief only when the command cannot
continue and the user asks for them.

## Do not

- Ask for a human approval during execution
- Build, verify or land by hand while `deliver run` works
- Write the store while `deliver run` works
- Write a second blueprint for the phase
- Set a work item to `done` by hand
- Merge the pull request

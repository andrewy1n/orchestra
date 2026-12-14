---
name: deliver
description: >-
  Starts `orchestra deliver start` on one planned phase and polls
  `orchestra deliver poll` until the Ready or Draft pull request is open. The
  detached worker builds the waves, verifies, reviews, repairs and lands with no
  mid-execution human approval. `plan` writes the blueprint first.
---

# Deliver

Build a planned phase with a detached worker so long runs do not hit shell or
tool timeouts. Get the shared rules with `orchestra workflow brief --skill deliver`.
If `orchestra` is not on PATH, stop and tell the user to install orchestra. Zero
mid-execution human approvals. `align` settles the phase. `plan` writes its
blueprint and work items. `close` runs after merge.

## Steps

1. Start the detached worker from the primary checkout. `deliver start` checks preflight and returns immediately; progress lines go to `<git-common-dir>/orchestra/deliver/<phase-slug>/run.log`.

```bash
orchestra deliver start <phase-slug>
```

2. Poll until the run finishes. Use `--wait 300` so each poll stays well under command timeouts while the detached worker keeps running across polls.

```bash
orchestra deliver poll <phase-slug> --wait 300
```

| Exit code of `orchestra deliver poll` | Action |
| --- | --- |
| 0 | Report the Ready pull request. |
| 1 | Report the Draft pull request and its blocker. |
| 3 | Poll again with `orchestra deliver poll <phase-slug> --wait 300`. |
| other | If `reason` is `crashed`, poll again with `--wait 300`. That poll starts the worker again. Otherwise report the error from `error` or `worker_log`. Fix what it names, then run `orchestra deliver start <phase-slug>` again. |

A second `deliver start` continues from the first unfinished step. When the
command refuses a phase with no blueprint or no work item, tell the user to run
`plan`. When the phase body has no `## Landing` section, use `align`.

Use `orchestra deliver cancel <phase-slug>` if the user asks to stop an active
run. Use the manual recovery steps in the brief only when the driver cannot
continue and the user asks for them.

## Do not

- Ask for a human approval during execution
- Build, verify or land by hand while `deliver start` works
- Write the store while the detached worker runs
- Write a second blueprint for the phase
- Set a work item to `done` by hand
- Merge the pull request

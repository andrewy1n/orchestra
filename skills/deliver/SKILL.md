---
name: deliver
description: >-
  Starts `orchestra deliver start` on one planned phase and polls
  `orchestra deliver poll` until the run finishes. The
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

2. Poll until the run finishes. The detached worker keeps running between polls.

```bash
orchestra deliver poll <phase-slug> --wait 300
```

Report the pull request URL and whether it is Ready or Draft. Report whether
the run merged, awaits approval, or stopped at a blocker. Include any
blocker with a Draft pull request. If the worker reports `reason: crashed`,
poll again with `--wait 300` to restart it. For other errors, use the error
and worker log to diagnose the failure before starting it again.

When the blueprint declares `### Demonstrations`, the run captures the probe
output at the merge base and at HEAD during review. A read-only reviewer audits
the probe and the output. A change to that output makes the review run again.
A Ready pull request needs the reviewed output, or the run lands a Draft.

When the blueprint declares UI scenarios, a `tour` job writes or corrects the
script under `.suite/tour/`. The run executes it at the merge base and HEAD
before each review. The reviewer opens its images and reports a UI defect with a
blocking finding. A pass records the tour digest, and a Ready pull request needs
that digest, or the run lands a Draft.

Use `orchestra deliver run <phase-slug>` to run the same workflow in the
foreground. Starting either mode again continues from the first unfinished
step. If the blueprint or work items are missing, use `plan`. If the phase
has no `## Landing` section, use `align`.

Use `orchestra deliver cancel <phase-slug>` if the user asks to stop a
detached run.

If a Draft names a contract contradiction and a human fixed its cause, run
`orchestra deliver resolve <phase-slug>`, then start deliver again.

## Do not

- Ask for a human approval during execution
- Build, verify or land by hand while `deliver start` works
- Write the store while the detached worker runs
- Write a second blueprint for the phase
- Set a work item to `done` by hand
- Merge the pull request

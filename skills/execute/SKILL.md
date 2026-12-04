---
name: execute
description: >-
  Dispatch ready work-items within the selected phase scope and land their
  evidence. Use when the workflow routes to execute.
---

# Execute tasks

Requires `canon` and `orchestra` on PATH. Run `orchestra workflow brief <phase> execute` for your instructions, or use the `brief` that `orchestra workflow next` returns. If `orchestra` is not on PATH, stop and tell the user to install orchestra.

## Own

- Dispatch only ready work-items in the requested phase scope.
- Record execution evidence through task landing.
- Integrate passing task branches at each wave boundary.
- Stop after the selected execution step. Verification stays separate.

## Steps

1. Resolve the focus and selected phases from the handoff. Read
   `orchestra view plan --effort <focus>` and blocking questions for that
   effort. Do not dispatch another effort or work blocked by an open plan
   review. Scope questions about one task to `task:<task-slug>` and its phase.
   Continue independent tasks. Retry eligible `in_progress` tasks first.
2. Run:

```bash
orchestra wave start <phase-slug>
```

   Dispatch only the lowest ready wave. Stop if executors disagree, no task is
   ready, or a task branch conflicts while refreshing the phase tip.
3. Follow each task brief verbatim. A subagent receives only its assigned
   write root, brief, scope, constraints, frozen oracle paths, and kind
   instruction. Subagents return evidence as JSON. They never write the store
   or `.canon/`. Inline work follows the same boundary. Confirm the runner
   records the expected TDD failure before implementation starts.
4. Land each task with `orchestra task land`. It commits the task branch,
   records the report, and runs active acceptance checks.

   | Exit code of `orchestra task land` | Action |
   | --- | --- |
   | other | Follow verify for that task. Keep its branch out of the merge. Continue independent tasks when the issue affects only that task. |

5. Run `orchestra wave end <phase-slug>`. Do not resolve merge conflicts or
   merge task branches by hand. A merge conflict opens a blocking question;
   leave it unresolved and stop.
   When tasks need competing behavior, leave the question open and ask the user.
6. Continue ready waves only while the selected operation includes execute.
   After the last passing wave, report what landed and hand off to verify.

## Do not

- Dispatch when `derived.ready` is false
- Recompute wave numbers or expand selected phase scope
- Write execution reports from chat memory
- Close tasks directly or reopen a done task
- Edit frozen oracle files or create runner check-runs by hand
- Resolve a merge conflict outside `orchestra wave resolve`
- Run reviewer, suite, phase gate, proof packet, or phase closure here

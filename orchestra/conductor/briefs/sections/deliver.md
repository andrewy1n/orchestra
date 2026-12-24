# Deliver

`orchestra deliver run {phase}` builds a planned phase from the primary checkout. It runs the waves, `phase-verify`, the review and the repair rounds, writes the Outcome and lands a pull request. Agent jobs do the build, fix, resolve, repair, review and outcome work. The command is the only store writer. Running it approves the blueprint. Use `orchestra deliver start {phase}` and `orchestra deliver poll {phase}` for a detached run of the same workflow.

It needs an active `score:blueprint`, at least one `score:work-item`, a passing `orchestra blueprint check` and a `## Landing` section. `plan` writes the blueprint and the work items. A refusal writes no store record. When the blueprint or a work item is missing, run `plan`. When `## Landing` is missing, use `align`.

Zero mid-execution human approvals. It lands a Ready pull request when the gate holds. A contract question, an exhausted retry limit, a repair circuit breaker or a gate that does not hold opens a Draft pull request and names the blocker. Report the pull request URL, whether it is Ready or Draft, and the blocker when there is one. Progress lines go to stderr. The log is under `<git-common-dir>/orchestra/deliver/{phase}/`.

A second run reads the store and git and continues from the first unfinished step.

A repair round that ends with `contract-contradiction` keeps blocking later runs. After a human fixes the cause, run `orchestra deliver resolve {phase}` to record a correction of that repair pass. The command fails when the phase has no active contradiction. Then run `deliver run` again so verification starts at the current HEAD.

The command adds this `## Outcome` to the phase record before it lands:

```markdown
## Outcome

### Landed

- <what landed>

### Deviations

- [plan] <difference from the plan>

### Provides

- confirmed: <exact phase Provides entry>

### Deferred

- <work left for later, or none>

### Met exit criteria

- <milestone Exit criterion that now holds, copied word for word>
```

Tag each deviation with `[plan]` for a plan error or gap, `[code]` for an implementation difference, `[env]` for an environment constraint, or `[scope]` for an agreed scope change. Mark each phase `## Provides` entry once using `- confirmed: <entry>` or `- broken: <entry>`, copying the entry word for word. Write `none` for no deviations or no Provides entries.

Write `none` under `### Met exit criteria` when no milestone criterion holds. `close` matches each line against the milestone.

Do not create `fix-*` or `verify-*` work items, acceptances, or step-reviews.

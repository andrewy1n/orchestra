# Deliver

Use the active `score:blueprint` for {phase} when one exists; running `deliver` approves it. Else compile one just in time from the milestone, the `## Outcome` of each earlier phase in the milestone, the architecture records and the current code. Follow the blueprint template. Set `contract_sha256` to the output of `orchestra blueprint-hash <blueprint-body.md>`. The payload also carries `requirements`, `domain`, `phase`, `effort`, and `protected_paths`.

Create the initial `score:work-item` records only. Run `orchestra blueprint check --phase {phase}` before the first wave. Build them with `orchestra wave start`, `orchestra task land` and `orchestra wave end`. Run the checks bound to `phase-verify`, then the independent reviewer. Run `orchestra repair plan`, `orchestra repair start`, and `orchestra repair end` for parallel repair.

Zero mid-execution human approvals. Land a Ready pull request with `orchestra land --phase {phase}`. A contract contradiction or a repair circuit breaker opens a Draft pull request with `orchestra land --phase {phase} --draft`.

Before either land, supersede the phase record. Keep its sections and add `## Outcome`:

```markdown
## Outcome

### Landed

- <what landed>

### Deviations

- <difference from the plan, or none>

### Deferred

- <work left for later, or none>

### Met exit criteria

- <milestone Exit criterion that now holds, copied word for word>
```

Write `none` under `### Met exit criteria` when no milestone criterion holds. `close` matches each line against the milestone.

Do not create `fix-*` or `verify-*` work items, acceptances, or step-reviews.

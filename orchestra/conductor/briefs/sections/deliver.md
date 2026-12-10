# Deliver

`orchestra deliver run {phase}` builds a planned phase. It runs the waves, `phase-verify`, the review and the repair rounds, writes the Outcome and lands a pull request. Agent jobs do the build, fix, resolve, repair, review and outcome work. The command is the only store writer. Running it approves the blueprint.

It needs an active `score:blueprint`, at least one `score:work-item`, a passing `orchestra blueprint check` and a `## Landing` section. `plan` writes the blueprint and the work items.

Zero mid-execution human approvals. It lands a Ready pull request when the gate holds. A contract question, an exhausted retry limit, a repair circuit breaker or a gate that does not hold opens a Draft pull request. The log is under `<git-common-dir>/orchestra/deliver/{phase}/`.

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

## Manual recovery

Use these steps only when `deliver run` cannot continue. Build the tasks with `orchestra wave start`, `orchestra task land` and `orchestra wave end`. Run the checks bound to `phase-verify`, then the independent reviewer. Run `orchestra repair plan`, `orchestra repair start`, and `orchestra repair end` for parallel repair. Land a Ready pull request with `orchestra land --phase {phase}`, or a Draft with `orchestra land --phase {phase} --draft`.

1. The phase body needs the `## Landing` section that `align` shows. Use `align` to add it when it is missing. Then create the phase worktree from the primary checkout, unless `plan` already created it:

```bash
git worktree add -b phase/{phase} .worktrees/{phase} main
```

2. Check the plan before the first wave. Fix each problem that it names.

```bash
orchestra blueprint check --phase {phase} --cwd <phase-worktree>
```

3. Build in waves. `wave start` prints one `write_root` for each task. Build each task there. Write its evidence file in the shape that `orchestra task land --schema` prints. `task land` commits the task, runs the `task-close` checks and closes it. Fix a refused task and land it again. Repeat until every work item is done.

```bash
orchestra wave start {phase} --json
orchestra task land <item-slug> --evidence <evidence-file>
orchestra wave end {phase}
```

   When `wave end` reports a conflict, edit the files in the phase worktree, `git add` them, and run `orchestra wave resolve {phase} <item-slug>`.

4. Run phase-verify from the phase worktree.

```bash
orchestra levels start --trigger phase-verify --phase {phase} --cwd <phase-worktree>
orchestra levels poll --run-id "<run-id>" --cwd <phase-worktree>
orchestra levels collect --run-id "<run-id>" --phase {phase} --effort {effort} --cwd <phase-worktree>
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
| 4 | Continue to the reviewer. |
| other | Stop and ask. |

5. Run the independent reviewer on the review brief. Use the `reviewer` agent, or the reviewer prompt in the skill brief. The reviewer writes no store records. Save its output to a file and record it:

```bash
orchestra review-brief --phase {phase} --base main --phase-head <phase-head> --cwd <phase-worktree>
orchestra levels record --check review --trigger phase-verify --phase {phase} --effort {effort} --input <review-file> --cwd <phase-worktree>
orchestra gate {phase} --cwd <phase-worktree>
```

6. Repair failed checks and blocking findings. The failures file is a JSON list of objects with `fingerprint`, `summary` and `files`.

```bash
orchestra repair plan --phase {phase} --failures-file <failures-file>
orchestra repair start --phase {phase} --failures-file <failures-file> --json
orchestra repair-brief --phase {phase} --lane <lane> --failures-file <failures-file> --cwd <phase-worktree>
orchestra repair end --phase {phase} --round <n> --base-revision <sha> --lane <lane> --fingerprint <fingerprint> --addressed <fingerprint>
```

   Commit each lane in its `write_root` before `repair end`. Repeat `--lane`, `--fingerprint` and `--addressed` for each one. Then run steps 4 and 5 again at the new head.

7. Record the Outcome. Keep the sections of the phase body and add `## Outcome` in the shape that the brief gives.

```bash
canon list --type score:phase --subject "{phase}" --exact-subject --full
canon supersede --type score:phase --id <phase-id> \
  --expected-revision <revision> --body-file "<phase-body.md>"
```

8. Land from the phase worktree. `land` builds the proof packet. A contract contradiction or a repair circuit breaker opens a Draft PR. Otherwise open a Ready PR.

```bash
orchestra land --phase {phase} --cwd <phase-worktree>
orchestra land --phase {phase} --draft --cwd <phase-worktree> --blocker-summary "<blocker>"
```

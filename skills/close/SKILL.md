---
name: close
description: >-
  After the pull request merges, close the phase from the primary
  checkout. Architecture updates belong to the close command.
---

# Close

Run this after the pull request merges, from the primary checkout. Deliver
closes the phase itself when it merges the pull request, so use this skill for
a manual close or to address a refusal.
Get the shared rules with `orchestra workflow brief --skill close`.
If `orchestra` is not on PATH, stop and tell the user to install orchestra.

## Steps

1. Confirm the pull request for the phase has merged. Stay on the
   primary checkout.
2. Run the close command. It updates architecture and removes the phase
   worktrees and branches. Approved artifact revisions stay in the store.
   Do not write `score:position` yourself.

```bash
orchestra close --phase <phase-slug>
```

3. When close refuses because the phase has no `## Outcome`, write it from
   the merged pull request. Add `### Landed`, `### Deviations`,
   `### Deferred` and `### Met exit criteria`. Then run close again.

```bash
canon list --type score:phase --subject "<phase-slug>" --exact-subject --full
canon supersede --type score:phase --id <phase-id> \
  --expected-revision <revision> --body-file "<phase-body.md>"
```

4. Read `milestone` in the output. Tell the user the `later_phases`. After
   the last phase, tell the user each criterion with `met` false. Unmet
   criteria do not block. Offer `plan` or `deliver` for the next phase.

## Do not

- Write `score:position`
- Run close before the pull request merges
- Run close from the phase worktree
- Delete phase artifacts from the store or edit architecture records by hand

---
name: close
description: >-
  After the pull request merges, close the phase from the primary
  checkout. Architecture updates belong to the close command.
---

# Close

Run this after the pull request merges, from the primary checkout. Deliver
closes the phase itself when it merges the pull request, and a running dashboard
closes a phase merged on GitHub. Use this skill for a manual close or to address
a refusal.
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

3. When close refuses the `## Outcome`, write or correct it from the
   merged pull request. Include `### Landed`, `### Deviations`, `### Provides`,
   `### Deferred` and `### Met exit criteria`. Start each deviation with
   `[plan]` for a plan error or gap, `[code]` for an implementation
   difference, `[env]` for an environment constraint, or `[scope]` for an
   agreed scope change. Repeat each phase Provides entry word for word as
   `- confirmed: <entry>` or `- broken: <entry>`. Write `none` for no deviations
   or no Provides entries. Then run close again.

```bash
canon list --type score:phase --subject "<phase-slug>" --exact-subject --full
canon update --type score:phase --id <phase-id> \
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

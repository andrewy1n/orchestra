---
name: close
description: >-
  After the pull request merges, close the phase from the primary
  checkout. Architecture updates belong to the close command.
---

# Close

Run this after the pull request merges, from the primary checkout.
Get the shared rules with `orchestra workflow brief --skill close`.
If `orchestra` is not on PATH, stop and tell the user to install orchestra.

## Steps

1. Confirm the pull request for the phase has merged. Stay on the
   primary checkout.
2. Run the close command. It updates architecture and removes the phase
   worktrees and branches. Phase artifacts stay in the repository.
   Do not write `score:position` yourself.

```bash
orchestra close --phase <phase-slug>
```

## Do not

- Write `score:position`
- Run close before the pull request merges
- Run close from the phase worktree
- Delete phase artifacts or edit architecture records by hand

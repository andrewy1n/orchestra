# Close

After the pull request for {phase} merges, run close from the primary checkout:

`orchestra close --phase {phase}`

Close refuses a phase with no `## Outcome`. Tell the user the later phases of the milestone and each unmet milestone Exit criterion that close prints. Unmet criteria do not block. `plan` or `deliver` takes the next phase.

Do not write `score:position` in this skill. Architecture updates are the command's job. Approved artifact revisions stay in the store.

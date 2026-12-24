# Close

After the pull request for {phase} merges, run close from the primary checkout:

`orchestra close --phase {phase}`

Write or correct `## Outcome` from the merged pull request if close refuses it. Include `### Landed`, `### Deviations`, `### Provides`, `### Deferred` and `### Met exit criteria`. Start each deviation with `[plan]`, `[code]`, `[env]` or `[scope]`. Repeat each phase Provides entry word for word as `- confirmed: <entry>` or `- broken: <entry>`. Write `none` for no deviations or no Provides entries. Close accepts broken marks and reports them in `provides`. Tell the user the later phases of the milestone and each unmet milestone Exit criterion that close prints. Unmet criteria do not block. `plan` or `deliver` takes the next phase.

Do not write `score:position` in this skill. Architecture updates are the command's job. Approved artifact revisions stay in the store.

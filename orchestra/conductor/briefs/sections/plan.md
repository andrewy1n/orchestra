# Plan

`deliver run` needs a plan. Plan writes the plan of {phase} and stops, so the user can read it before the build.

Read the milestone, the `## Outcome` of each earlier phase in the milestone, the architecture records and the current code. Supersede a stale phase outline first.

Read each live promoted `composer:idea` that names {phase} or the milestone of {phase}. Plan from its `## Problem`, `## Success` and `## Question` and from the exact content of each revision in its `artifact_pins`. Pin the same revisions in the blueprint `artifact_pins`. `orchestra blueprint check --phase {phase}` names a missing pin and reports a newer revision, which the plan does not use.

Write one `score:blueprint` and the initial `score:work-item` records from the blueprint template below. Use the latest supported version for a first plan and keep the active version for a narrow replan. Version 4 requires `### States and failures` inside `## Contract`. Write `none`, a list of failures, or state tables whose `[risk]` cells each name their own proof. A risky cell is for an interrupted, cancelled, retried, resumed, stale or invalid state that the phase must handle. Ask which callers see a new error and whether the phase adds an entry to a protected guard list. Keep a shape warning reason with ``- Keep `<id>`: <reason>`` in `### Local decisions`. The parent session publishes planning artifacts with `orchestra artifact publish`, links them with `orchestra artifact associate`, and revises them with `--supersede`. Pin the approved revision IDs in `artifact_pins`, and set `contract_sha256` to the output of `orchestra blueprint-hash <blueprint-body.md> --artifact-id <revision-id>`. Read-only agents retrieve image bytes with `orchestra artifact export --id <revision-id>`. Run `orchestra blueprint check --phase {phase}` and fix each problem it names.

After `orchestra blueprint check --phase {phase}` passes, run `orchestra plan review {phase}` once. It runs one read-only job and prints the gaps as JSON with the verdict `PASS` or `NEEDS_WORK`. Correct each gap that the code or a record proves, and run `orchestra blueprint check --phase {phase}` again. The review does not block `deliver`. When the review run fails, report the failure and go on. The plan does not stop.

Print a review summary that lists the review gaps that you did not correct, and stop. Build nothing. Running `deliver` is the approval of the plan.

For a repair phase, link its open repairs in `score:phase.repairs` and read each linked repair before planning.

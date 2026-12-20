# Plan

`deliver run` needs a plan. Plan writes the plan of {phase} and stops, so the user can read it before the build.

Read the milestone, the `## Outcome` of each earlier phase in the milestone, the architecture records and the current code. Supersede a stale phase outline first.

Write one `score:blueprint` and the initial `score:work-item` records from the blueprint template below. Use the latest supported version for a first plan and keep the active version for a narrow replan. The parent session publishes planning artifacts with `orchestra artifact publish`, links them with `orchestra artifact associate`, and revises them with `--supersede`. Pin the approved revision IDs in `artifact_pins`, and set `contract_sha256` to the output of `orchestra blueprint-hash <blueprint-body.md> --artifact-id <revision-id>`. Read-only agents retrieve image bytes with `orchestra artifact export --id <revision-id>`. Run `orchestra blueprint check --phase {phase}` and fix each problem it names.

Print a review summary and stop. Build nothing. Running `deliver` is the approval of the plan.

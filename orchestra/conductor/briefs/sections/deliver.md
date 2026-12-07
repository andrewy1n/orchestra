# Deliver

Compile one `score:blueprint` for {phase} just in time. The body has `## Contract` and `## Implementation Plan`. Set `contract_sha256` to the output of `orchestra blueprint-hash <blueprint-body.md>`. The payload also carries `requirements`, `domain`, `phase`, `effort`, and `protected_paths`.

Create the initial `score:work-item` records only. Build them with `orchestra wave start`, `orchestra task land` and `orchestra wave end`. Run the checks bound to `phase-verify`, then the independent reviewer. Run `orchestra repair plan`, `orchestra repair start`, and `orchestra repair end` for parallel repair.

Zero mid-execution human approvals. Land a Ready pull request with `orchestra land --phase {phase}`. A contract contradiction or a repair circuit breaker opens a Draft pull request with `orchestra land --phase {phase} --draft`.

Do not create `fix-*` or `verify-*` work items, acceptances, or step-reviews.

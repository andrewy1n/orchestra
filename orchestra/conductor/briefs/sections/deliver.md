# Deliver

Compile one `score:blueprint` for {phase} just in time. The body has `## Contract` and `## Implementation Plan`. Set `contract_sha256` with `compute_contract_sha256` in `orchestra/score/planning/blueprint.py` over the Contract section. The payload also carries `requirements`, `domain`, `phase`, `effort`, and `protected_paths`.

Create the initial `score:work-item` records only. Build them in the phase worktree. Run the checks bound to `phase-verify`, then the independent reviewer. Run `orchestra repair plan`, `orchestra repair start`, and `orchestra repair end` for parallel repair.

Zero mid-execution human approvals. Land a Ready pull request with `orchestra land`. A contract contradiction or a repair circuit breaker opens a Draft pull request with `orchestra land --draft`.

Do not create `fix-*` or `verify-*` work items, acceptances, or step-reviews.

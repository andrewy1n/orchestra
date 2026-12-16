## Contract

### Requirements

- **R1:** `orchestra/conductor/tasks/task_checks.py` and `orchestra/conductor/tasks/close/task_close.py` use `resolve_verification_plan(..., scope="task")` so task close runs only fast `trigger = "task-close"` checks matching changed files plus targeted task acceptances, and mandatory red-before-green TDD close refusal is retired on ordinary tasks (preserving opt-in `tuner:manifest` claim gates and `oracle_policy == "frozen"` checks).
- **R2:** `orchestra/conductor/landing/gate.py` simplifies phase gating via `resolve_verification_plan(..., scope="phase")` to check `work-items-done` and all `block` obligations at worktree `HEAD` (including standing constraints and blocking reviewer pass with `head-descends-from-review` and zero open human findings), ensuring `surface` and `advise` obligations never fail the gate while `orchestra land --draft` remains available.
- **R3:** `orchestra/conductor/landing/proof.py` (with `orchestra/conductor/schemas/conductor.json` updated cleanly for backward compatibility with stored records) renders structured Proof Packets containing `## Summary`, `## Verified (Block)`, `## Surface (Human Eyes)` (applying silence-on-green rules for trust-surface edits, unbacked obligations, test churn/meta gaps, and non-blocking reviewer notes), `## Advisory`, and `## Diff`.
- **R4:** `orchestra/conductor/verification/review/review_brief.py` adds `## Verification Plan Summary` before `## Phase diff` (listing mechanically proved `Block` obligations and surfaced signals while excluding builder execution reports, check-run bodies, assessments, and Implementation Plan), and `agents/reviewer.prompt.md` + generated outputs (`uv run python -m installer.agents --write`) update reviewer blocking rules (`blocking: true` vs non-blocking `judgment`).

### Proof intent

- R1: `tests/conductor/test_task_close_decision.py` and `tests/conductor/test_task_land_close.py` verify fast `scope="task"` obligation checking and TDD close without red-before-green ceremony while preserving manifest and frozen-oracle enforcement.
- R2: `tests/conductor/test_gate.py` verifies `work-items-done`, `VerificationPlan.blocking` obligations at `HEAD`, standing constraint blocking, `surface`/`advise` non-blocking behavior, and open human findings.
- R3: `tests/conductor/test_proof_packet_contract.py`, `tests/conductor/test_gate_and_draft_land.py`, and `canon validate` verify `Summary / Verified (Block) / Surface (Human Eyes) / Advisory / Diff` rendering, silence-on-green behavior, and historical store compatibility.
- R4: `tests/conductor/test_blueprint_review_and_repair_brief.py`, `tests/conductor/test_protected_path_review.py`, and `tests/installer/test_agent_generation.py` verify `## Verification Plan Summary` in reviewer briefs, exclusion of builder self-reports, and regenerated reviewer prompt sync.

### Non-goals

- Phase 27 does not implement the `meta-*` plugin packages (`meta-trust-surface`, `meta-test-churn`, `meta-base-replay`, `meta-diff-coverage`, `meta-sensitivity`) — those belong to Phase 28 (`meta-verifiers`).

## Implementation Plan

### Touchpoints

- `orchestra/conductor/tasks/task_checks.py`, `orchestra/conductor/tasks/close/task_close.py`, `tests/conductor/test_task_close_decision.py`, `tests/conductor/test_task_land_close.py`
- `orchestra/conductor/landing/gate.py`, `tests/conductor/test_gate.py`
- `orchestra/conductor/landing/proof.py`, `orchestra/conductor/schemas/conductor.json`, `tests/conductor/test_proof_packet_contract.py`, `tests/conductor/test_gate_and_draft_land.py`
- `orchestra/conductor/verification/review/review_brief.py`, `agents/reviewer.prompt.md`, `agents/reviewer.md`, `orchestra/conductor/briefs/sections/reviewer-prompt.md`, `tests/conductor/test_blueprint_review_and_repair_brief.py`, `tests/conductor/test_protected_path_review.py`

### Local decisions

- Clear `"sections"` on `conductor:proof-packet` in `orchestra/conductor/schemas/conductor.json` (while verifying the new `Summary / Verified (Block) / Surface (Human Eyes) / Advisory / Diff` structure in `proof.py` tests) so historical `Look / Machine / Attention / Diff` records in `.canon/` remain valid under `canon validate`.
- Keep `assertion_level_red` exported in `orchestra/conductor/tasks/close/task_close.py` for existing helper/packaging callers while retiring mandatory red-before-green refusal on un-frozen `tdd` acceptances.

### Risks and open questions

- Several existing tests in `tests/conductor/` assert legacy gate term names (`check-at-head:*`) or TDD red-first refusal messages; update those assertions cleanly to reflect the Phase 27 contract.

## Architecture Updates

none

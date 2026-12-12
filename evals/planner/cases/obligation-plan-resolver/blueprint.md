## Contract

- **R1:** `orchestra/canon/project_config.py` extends `CheckSpec` with `dimension`, `fidelity`, `disposition` (`block | surface | advise`), and optional `surfaces`, validates unknown values and conflicting `disposition`/`gate` pairs with `ProjectConfigError`, infers backward-compatible defaults from legacy `kind`/`gate`, parses `[verification.domains.<domain>]` with built-in domain profiles, and root `orchestra.toml` annotates all checks.
- **R2:** `orchestra/conductor/verification/plan.py` implements pure (zero-I/O) `resolve_verification_plan(...)` returning a typed `VerificationPlan` of `Obligation`s for both `"task"` and `"phase"` scopes, joining `ProjectConfig`, `composer:component`/`composer:interface` touched surfaces, catalog checks (with `scope`/`surfaces` filtering and quarantine downgrade), Blueprint/task requirements, active `score:standing-constraint` invariants, domain profile `unbacked` gaps, `base..head` trust-surface hits, and `EvidenceIndex` status at `HEAD` (including `meta-base-replay` escalation on `repair`).
- **R3:** `orchestra/conductor/verification/standing_constraints.py` resolves active, non-retired `score:standing-constraint` records directly via `Blueprint.standing_constraints` and touched component `area` / `targets`, retiring `score:design`-only pinning as the primary mechanism for Blueprint phases.
- **R4:** `orchestra view verification --phase <phase-slug> [--json]` renders the derived `VerificationPlan` grouped by disposition (`Block`, `Surface`, `Advisory`) and dimension with backing verifiers and `HEAD` statuses, remaining strictly read-only.

## Implementation Plan

1. Extend `orchestra/canon/project_config.py` with taxonomies, `CheckSpec` fields/inference/validation, `effective_disposition`, `[verification.domains.*]` parsing, and annotate root `orchestra.toml`.
2. Update `orchestra/conductor/verification/standing_constraints.py` for direct Blueprint + `area`/`targets` constraint resolution.
3. Implement `Obligation`, `VerificationPlan`, and pure `resolve_verification_plan(...)` in `orchestra/conductor/verification/plan.py`.
4. Wire `orchestra view verification --phase <phase-slug> [--json]` in `orchestra/views/cli.py` and `orchestra/views/verification.py` (with `tests/interfaces/test_cli_flags.py` updated).

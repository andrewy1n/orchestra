# Verification Model — Milestone Plan (`evidence-layer / verification-model`)

This directory is the shared reference plan and contract set for the `verification-model` milestone under effort `evidence-layer` (phases 25–28). A `deliver` agent implementing any phase in this milestone can pin the relevant artifact(s) below into the phase Blueprint (`--artifact`).

## Why this milestone exists

Orchestra currently models verification primarily along one axis: execution cadence and runtime budget (`[levels.*]` in `orchestra.toml`). Separately, local edit/commit hooks (`.claude/hooks/gate_file_guard.py`, `.githooks/pre-commit`) police protected files in the inner loop, creating setup and workflow friction without providing a true trust boundary.

This milestone replaces that with a constructable **Verification Model**:
1. **No local hook banning.** Agents work freely in worktrees; trust-surface edits are audited against `base` and surfaced transparently at phase/PR time, with CI on the PR head as the authoritative seal.
2. **Obligations, not just levels.** Verifiers declare *what* they prove (`dimension`, `fidelity`) and *how* they act (`disposition: block | surface | advise`). `[levels.*]` remains strictly the execution scheduler (cadence, budgets, reuse, CI parity).
3. **Fast tasks, full phases.** Task closing runs only fast, task-local checks. Cross-cutting invariants, regression suites, meta-verifiers, and the independent reviewer run at phase verification.
4. **Blocking reviewer, empowered by the plan.** The AI reviewer still blocks on concrete bugs, spec gaps, invariant violations, and missing tests, and now receives the derived Verification Plan + surfaced signals so it focuses where automated checks are blind.
5. **Falsifiability over TDD ceremony.** Mandatory task-level red-before-green gating is replaced by differential `base` replay, diff-scoped branch coverage, test-churn auditing, and capped hunk-revert / micro-mutation sensitivity.

## Artifacts in this directory

| File | Scope | Used by phases |
|---|---|---|
| [`config-and-plan-schema.md`](./config-and-plan-schema.md) | `orchestra.toml` additions, backward-compat inference, `Obligation` & `VerificationPlan` types, `resolve_verification_plan(...)` rules | 25, 26, 27, 28 |
| [`proof-packet-and-review-contract.md`](./proof-packet-and-review-contract.md) | `Verified / Surface / Advisory` Proof Packet format, Reviewer brief additions, simplified `gate.py`, fast task-local `task-close` | 25, 27, 28 |
| [`meta-verifiers-spec.md`](./meta-verifiers-spec.md) | Specs for M1–M6 meta-verifiers, reuse of existing `tuner`/`semgrep`/`scripts` code, caps, timeouts, and domain calibration | 25, 28 |

## Architecture & Package Layer Rules

All new code MUST respect the `Orchestra package layers` import contract in `pyproject.toml` (`uv run lint-imports --no-cache`):

```text
cli
 └─ stage
     └─ views | sessions | metrics
         └─ conductor | composer
             └─ score | tuner        (composer must NOT import tuner; score must NOT import tuner)
                 └─ canon
                     └─ tools
```

Module ownership for this milestone:
- **`orchestra.canon.project_config`**: Parse and validate `dimension`, `fidelity`, `disposition`, `[verification.trust_surface]`, and `[verification.domains.*]` with backward-compatible defaults.
- **`orchestra.tuner`**: Own check selection metadata and the meta-verifier plugins (`meta-trust-surface`, `meta-test-churn`, `meta-base-replay`, `meta-diff-coverage`, `meta-sensitivity`), reusing `orchestra.tuner.authoring.{audit,lint}` and `orchestra.tools.Git`.
- **`orchestra.conductor.verification`**: Own the pure `resolve_verification_plan(...)` resolver (joining `ProjectConfig`, `composer:component`, `score:standing-constraint`, `score:blueprint`, and changed paths), standing-constraint evaluation against Blueprints, and `review_brief.py`.
- **`orchestra.conductor.landing`**: Own simplified `gate.py` (evaluating `block` obligations at `HEAD`) and structured `proof.py` (`Verified / Surface / Advisory`).
- **`orchestra.conductor.tasks`**: Own narrowed fast task-local `task_close.py` / `task_checks.py`.
- **`orchestra.views`**: Render the derived Verification Plan in `orchestra view verification`.

Follow `DESIGN.md`: keep decision functions pure (no I/O inside `resolve_verification_plan` or gate evaluation), persist only plan/evidence records, derive state on read, and avoid `Any` / `typing.cast` (`uv run basedpyright`).

## Phase Sequence

### Phase 25 — `trust-surface-no-hooks` (domain: `guard-security`)
- **Goal:** Remove local edit-time and pre-commit gate-file banning hooks; replace them with `base..head` trust-surface auditing surfaced in Proof Packets and Reviewer briefs.
- **Key code changes:**
  - Add `[verification.trust_surface]` parsing to `orchestra/canon/project_config.py` and configure it in root `orchestra.toml`.
  - Implement `base..head` trust-surface diff (reading `trust_surface.paths` from `base`, never trusting `HEAD` to hide its own edits) and surface it in `proof.py` and `review_brief.py`.
  - Remove `protected-paths-match-blueprint` gate blocking from `orchestra/conductor/landing/gate.py`, drop `orchestra/conductor/verification/review/protected_paths.py` approval enforcement (keep glob matching if reused by trust-surface), remove `.githooks/pre-commit` gate-file banning, and update `AGENTS.md`, `README.md`, and briefs/skills that instruct `core.hooksPath` or `GATE_FILES_APPROVED`.
  - **One-time human step:** `.claude/hooks/gate_file_guard.py`, `.claude/gate-protected-paths.txt`, and `.claude/settings.json` are locked as `ALWAYS_HUMAN` by the existing hook being removed. The deliver agent removes all references, updates tests (`tests/test_gate_file_guard_hook.py`, `tests/test_pre_commit_guard.py`, `tests/conductor/test_protected_path_review.py`, `tests/conductor/test_declared_paths_cli.py`), and either opens the PR with a clear note for the human to delete those 3 files (or applies after human runs one removal commit). Once merged, no local hook blocks edits again.

### Phase 26 — `obligation-plan-resolver` (domain: `api-data`)
- **Goal:** Give verifiers semantic metadata and derive a typed `VerificationPlan` of `Obligation`s for any task or phase.
- **Key code changes:**
  - Extend `CheckSpec` in `orchestra/canon/project_config.py` with `dimension`, `fidelity`, `disposition` (`block | surface | advise`) and `[verification.domains.*]` defaults; infer defaults from legacy `kind`/`gate` when omitted.
  - Annotate root `orchestra.toml` checks with `dimension`, `fidelity`, `disposition`.
  - Implement pure `resolve_verification_plan(...)` in `orchestra/conductor/verification/plan.py` (see `config-and-plan-schema.md`).
  - Wire `score:standing-constraint` resolution directly by `area` / `targets` / Blueprint `standing_constraints` (retiring legacy `score:design`-only pinning in `orchestra/conductor/verification/standing_constraints.py`).
  - Expose the derived plan in `orchestra view verification` (and JSON output if supported by CLI conventions).

### Phase 27 — `phase-gate-and-proof-packet` (domain: `refactor`)
- **Goal:** Drive `task-close`, `review-brief`, `gate`, and `proof` directly from the derived `VerificationPlan`.
- **Key code changes:**
  - Narrow `task-close` (`orchestra/conductor/tasks/close/task_close.py`, `task_checks.py`) to run only fast, task-local obligations (`scope == "task"`); remove mandatory red-before-green TDD close refusal (keep optional runner verification for tasks that declare checks).
  - Update `orchestra/conductor/landing/gate.py` to check two clean terms: (1) initial work-items done, (2) all `block` obligations in the phase `VerificationPlan` passed at `HEAD` (including blocking reviewer pass with no open human findings).
  - Rewrite `orchestra/conductor/landing/proof.py` to render `## Verified (Block)`, `## Surface (Human Eyes)`, and `## Advisory` per `proof-packet-and-review-contract.md`.
  - Update `orchestra/conductor/verification/review/review_brief.py` and `orchestra/conductor/briefs/sections/reviewer-prompt.md` so the reviewer receives the derived Verification Plan (proved vs. unbacked obligations + trust-surface/meta deltas) while still excluding builder self-reports. Regenerate agent prompts (`python -m installer.agents --write`).

### Phase 28 — `meta-verifiers` (domain: `guard-security`)
- **Goal:** Add the "checking the checks" verifiers (`M1`–`M6`) as first-class `tuner` plugins wired into the phase verification plan.
- **Key code changes:**
  - Implement plugins registered under `orchestra.tuner.verify` (and `orchestra.plugin_config` in `pyproject.toml`):
    - `meta-trust-surface` (M1: trust-surface diff + unruled policy weakenings, absorbing `scripts/check_lint_config.py` logic)
    - `meta-test-churn` (M2: deleted/renamed tests, new skips, assertion hygiene reusing `tuner/authoring/lint.py` + mock-density heuristic)
    - `meta-base-replay` (M3: overlay diffed test files onto `base` worktree; `block` on `repair`, `surface` on `deliver`, inverted on `refactor`)
    - `meta-diff-coverage` (M5: diff-scoped branch coverage on changed lines/branches; `surface`)
    - `meta-sensitivity` (M4 + capped M5 micro-mutation: hunk-revert sensitivity reusing `tuner/authoring/audit.py` + capped operator mutations on covered changed lines; `surface`, skipped on `refactor`)
  - Verify M6 (HEAD integrity & CI `merge-evidence` alignment) is enforced cleanly at gate / merge-evidence.
  - Wire defaults into root `orchestra.toml` and update `README.md`, `CONCEPTS.md`, and `DESIGN.md`.

## Delivery Checklist (Every Phase)

Before opening/landing each phase PR, verify:
- `uv run basedpyright`
- `uvx ruff@0.13.1 check .` and `uvx ruff@0.13.1 format --check .`
- `uv run lint-imports --no-cache`
- `canon validate`
- Affected unit/integration tests + full 3-group pytest suite at phase end
- Update `AGENTS.md`, `CONCEPTS.md`, `DESIGN.md`, or `README.md` when a persisted contract or workflow rule changes.

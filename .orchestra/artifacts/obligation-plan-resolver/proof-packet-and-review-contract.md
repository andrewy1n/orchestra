# Artifact 2: Proof Packet, Reviewer Brief, Task-Close, and Phase Gate Contract

This contract defines how the derived `VerificationPlan` drives task closing, phase verification, the AI reviewer, the phase gate, and the PR Proof Packet.

---

## 1. Task-Close Contract (Fast, Task-Local Only)

When `orchestra task land <item-slug>` runs:
- Resolve `VerificationPlan` with `scope="task"` using the task's diff (`phase-branch..task-head`).
- Run only checks bound to `trigger = "task-close"` whose `scope` matches the task's changed files, plus the task's own targeted test command(s).
- **Do NOT run** whole-repo test suites, wheel smoke tests, full Semgrep scans, meta-verifiers, or the AI reviewer at task close.
- **Retire mandatory TDD red-before-green refusal** in `orchestra/conductor/tasks/close/task_close.py`:
  - Remove the refusal requiring `red_check_run_id` / git-ancestry red-before-green / `assertion_level_red` on ordinary tasks.
  - Sensitivity is checked automatically at phase verify by `meta-base-replay` (M3), `meta-diff-coverage` (M5), and `meta-sensitivity` (M4) without inner-loop ceremony.
  - If a task still has an explicit `tuner:manifest` claim, manifest verdict gates may remain opt-in for claim-backed tasks.
- A task closes to `done` when its task-local `block` obligations pass at task `HEAD`.

---

## 2. Phase Gate Contract (`orchestra/conductor/landing/gate.py`)

Replace the current 4-term gate (which includes `protected-paths-match-blueprint`) with a clean, plan-driven gate:

1. **`work-items-done`**: Every initial `score:work-item` for the phase is in lifecycle state `done`.
2. **`plan-block-obligations-at-head`**: Every obligation in `VerificationPlan.blocking` has `status == "passed"` at the worktree's `HEAD` (including `review` with verdict `PASS` and zero open human findings).

Explicit non-blockers:
- `surface` obligations (trust-surface edits, deleted/modified existing tests, uncovered changed branches, unbacked domain expectations, reviewer advisory/judgment notes) **never** fail the gate.
- `advise` obligations **never** fail the gate.
- `orchestra land --draft` always remains available if a phase hits a repair circuit breaker or contract contradiction, attaching the exact Proof Packet showing which `block` obligations failed.
- Local edit/commit hooks are completely removed; CI (`merge-evidence`) provides the untamperable final seal on the PR head SHA.

---

## 3. Reviewer Brief Contract (`orchestra/conductor/verification/review/review_brief.py`)

The reviewer remains **independent** (read-only, no Canon writes, still excludes Implementation Plan, execution reports, and builder self-grades), and **retains blocking authority** (`verdict: NEEDS_WORK` when any finding has `blocking: true`).

### Additions to the Reviewer Brief
Add a `## Verification Plan Summary` section right before `## Phase diff`:

1. **Mechanically proved (`Block` passed):** compact one-line list of dimensions & checks already passing at `HEAD` (so the reviewer does not waste effort checking lint, types, or import layering).
2. **Surfaced signals to audit closely:**
   - **Trust-surface edits:** exact files modified from `base`'s `trust_surface.paths` (replaces the old `## Protected paths changed` section; reviewer does **not** automatically emit a `judgment` blocker just because a file was touched — instead it verifies whether the change weakens guarantees relative to the contract).
   - **Existing tests modified/deleted** (from M2 `meta-test-churn`): reviewer explicitly checks whether an existing guarantee was weakened.
   - **Unbacked obligations** (from `VerificationPlan.unbacked`): e.g., *"domain `api-data` expects `boundary` checks, none configured"* — reviewer inspects the diff for unhandled edge/error cases.
   - **Meta-verifier highlights** (from M3/M4/M5): e.g., tests that passed on `base`, uncovered changed branches, or `not_noticed` source hunks.

### Reviewer Blocking Rules (`orchestra/conductor/briefs/sections/reviewer-prompt.md`)
- **`blocking: true`** (causes `NEEDS_WORK`, routes to repair):
  - Concrete `behavior-bug`, `spec-gap`, `invariant-violation`, or `missing-test` with filled `requirement`, `trigger`, `consequence` (and `escape` for `missing-test`).
  - Also allowed when a trust-surface edit or deleted test silently weakens an agreed requirement or standing constraint without contract justification.
- **`blocking: false`** (surfaces in Proof Packet, does not block):
  - Advisory suggestions, minor polish, or `judgment` trade-offs that do not violate the contract.
  *(Note: Update the reviewer rule so `judgment` findings only block when they contradict an explicit contract requirement; otherwise they surface cleanly to the human on the PR.)*

---

## 4. Proof Packet Format (`orchestra/conductor/landing/proof.py`)

Render the Proof Packet body into four crisp sections (using silence-on-green rules to prevent alert fatigue):

```markdown
## Summary
- **Phase:** `<phase-slug>` (`<kind>` · domain: `<domain>`)
- **Commit:** `<head[:12]>` (base `<base>` at `<fork[:12]>`)
- **Gate:** `READY` | `BLOCKED` (draft)

## Verified (Block)
Grouped by dimension (omit empty dimensions):
- **Behavior:** `req:R1`, `req:R2`; `review` PASS at `<head[:12]>` (`<run-id>`)
- **Invariants:** `inv:<name>` passed (`<run-id>`)
- **Architecture:** `ruff-check`, `ruff-format`, `types`, `import-boundaries`, `semgrep-scan`
- **Regression & Integration:** `test-canon`, `test-tuner`, `test-orchestra`, `wheel-smoke`
- **Meta:** (only if any meta-verifier escalated to `block`, e.g., `meta-base-replay` on `repair`)

## Surface (Human Eyes)
Only render items that actually fired or have a gap; if everything is clean, print a single line: `None — trust surface untouched, no existing tests deleted, all obligations backed.`
- **Trust surface modified:** list of paths + brief diff summary (or omit if empty)
- **Existing tests modified/deleted:** counts + paths (or omit if empty)
- **Unbacked obligations:** list of unbacked domain/requirement obligations (or omit if empty)
- **Meta-verification gaps:** e.g., tests passing on `base`, uncovered changed branches (`file:line`), `not_noticed` hunks / surviving mutants (or omit if clean)
- **Reviewer judgment notes:** non-blocking `judgment` findings (or omit if none)

## Advisory
Collapsed or brief bullet list of non-blocking `advise` items (flaky retries, minor nits, quarantined checks). Omit section or print `None.` when empty.

## Diff
`git diff --stat <fork>..<head>`
```

### Anti-Fatigue Rules for `## Surface (Human Eyes)`
1. **Silence on green:** Never pad `## Surface` with passing checks.
2. **Diff-only scope:** Every meta finding is strictly scoped to `base..head`; never dump pre-existing repo debt into a phase PR.
3. **Domain calibration:** Suppress signals that are meaningless for the phase's domain (e.g., no hunk-revert noise on `refactor`).

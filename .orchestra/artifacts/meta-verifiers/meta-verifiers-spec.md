# Artifact 3: Meta-Verifiers Specification ("Checking the Checks")

This specification defines the six meta-verifiers (`M1`–`M6`) that verify the trustworthiness and sensitivity of checks without relying on local edit/pre-commit hook banning.

All meta-verifiers run strictly against `base..head` (diff-only, never reporting pre-existing repo debt) and are implemented as `tuner` plugins registered under `orchestra.tuner.verify` (plus `orchestra.plugin_config` in `pyproject.toml`). Every subprocess/git call must go through `CliTool` / `Git` from `orchestra.tools`.

---

## M1. `meta-trust-surface` — Trust-Surface & Policy-Weakening Diff

- **Plain English:** *"Did this branch edit verification configs, CI workflows, baselines, or weaken lint/type rules?"*
- **Dimension / Fidelity:** `meta` / `static`
- **Default Disposition:**
  - Trust-surface file edits: **`surface`** (never blocks; always listed in Proof Packet & Reviewer brief).
  - Unruled policy weakenings (e.g., bare `# pyright: ignore` without rule+reason, bare `# noqa`, or nested `pyrightconfig.json`/`ruff.toml` overrides): **`block`**.
- **Inputs & Implementation:**
  1. Read `[verification.trust_surface].paths` from `base` (always including `orchestra.toml`).
  2. Diff `base..head` file names; collect every path matching those globs.
  3. Reuse the comparison logic from `scripts/check_lint_config.py` (factored into a library module under `orchestra/tuner/`) to detect weakened `[tool.basedpyright]` / `[tool.ruff]` settings or unruled suppressions in changed Python files.
- **Output payload:** `{ "trust_surface_hits": [...], "policy_weakenings": [...], "unruled_suppressions": [...] }`.
- **Budget:** < 2s.

---

## M2. `meta-test-churn` — Test Churn & Hygiene Audit

- **Plain English:** *"Did this branch delete/skip existing tests, write tests with no real assertions, or mock out everything?"*
- **Dimension / Fidelity:** `meta` / `static`
- **Default Disposition:**
  - Unreasoned new skips or assertion-less tests in added/modified test functions: **`surface`** (or **`block`** when covered by `.semgrep/assertions` SARIF baseline).
  - Deleted/renamed existing tests and mock-heavy new tests: **`surface`** (handed to Reviewer to verify no existing guarantee was weakened).
- **Inputs & Implementation:**
  1. Inspect added/modified/deleted test files in `base..head` (`tests/**/*.py`, `*_test.py`, `test_*.py`).
  2. Parse AST at `base` vs `head` for modified/deleted test files to list exact removed/renamed `test_*` functions and classes.
  3. Detect newly added `@pytest.mark.skip`, `@pytest.mark.xfail`, or `pytest.skip(...)` lines in added hunks (generalizing `orchestra/tuner/authoring/lint.py` without requiring `.tuner/manifest.json`).
  4. Run `find_no_assert` from `orchestra/tuner/authoring/lint.py` on newly added test functions (recognizing helper functions whose name starts with `assert_` or `_assert_` to avoid false positives).
  5. Flag new test functions with high mock density (e.g., `monkeypatch.setattr` / `unittest.mock.patch` targeting the module modified in the same diff when > threshold).
- **Output payload:** `{ "deleted_tests": [...], "new_skips": [...], "no_assert_tests": [...], "mock_heavy_tests": [...] }`.
- **Budget:** < 5s.

---

## M3. `meta-base-replay` — Differential `base` Replay *(replaces mandatory TDD)*

- **Plain English:** *"If we drop just the new/changed tests onto `main` (before the fix), do they actually fail?"*
- **Dimension / Fidelity:** `meta` / `unit`
- **Default Disposition (calibrated by phase kind/domain):**
  - `kind == "repair"`: **`block`** if all new/changed regression tests *passed on `base`* (the bug test didn't reproduce the bug).
  - `kind == "deliver"` (non-refactor): **`surface`** any new/changed test that already passed on `base`.
  - `domain == "refactor"`: **inverted (`surface`)** — changed/added characterization tests are *expected* to pass on `base`; failing on `base` surfaces a potential behavior change.
- **Inputs & Implementation:**
  1. Identify test files added or modified in `base..head`. If none, skip cleanly with status `pass` (and note `no test diff`).
  2. Create a temporary detached git worktree at `merge-base(base, HEAD)` (reusing the worktree helper pattern in `orchestra/tuner/authoring/audit.py`).
  3. Copy only the added/modified test files from `HEAD` into that temporary worktree (leaving production code at `base`).
  4. Run the project's unit runner (`verify.unit.runner` from `orchestra.toml`) on *only* those changed test files, with a hard timeout (default 120s).
  5. Parse JUnit XML to classify each test node id:
     - `assertion_failed_on_base` (proved behavioral delta)
     - `error_on_base` (collection/import/signature error — expected for brand-new APIs)
     - `passed_on_base` (flag per calibration above)
  6. Always clean up the temporary worktree in `finally`.
- **Budget:** 10–60s (strictly scoped to diffed test files).

---

## M4. `meta-sensitivity` — Hunk-Revert & Capped Micro-Mutation Sensitivity

- **Plain English:** *"If we undo one small piece of our code change at a time (or flip a condition like `<` to `<=`), do any tests notice?"*
- **Dimension / Fidelity:** `meta` / `unit`
- **Default Disposition:** **`surface`** (never blocks; skipped automatically when `domain == "refactor"`).
- **Inputs & Implementation:**
  - **Part A — Hunk-revert sensitivity** (building directly on `orchestra/tuner/authoring/audit.py`, decoupled from `.tuner/manifest.json`):
    1. Extract non-test source hunks in `base..head`, skipping comment-only, docstring-only, import-sorting, and type-annotation-only hunks.
    2. Cap at `max_hunks = 15` (prioritizing hunks with control flow / returns / raises).
    3. Select targeted tests: diffed test files plus component-scoped tests (never full repo suite per hunk).
    4. In a temp worktree at `HEAD`, reverse-apply one hunk at a time and run targeted tests. Label `noticed` (assertion failure) vs. `not_noticed` (all tests still pass) vs. `inconclusive` (cannot revert cleanly / import error).
  - **Part B — Capped AST micro-mutation** (enabled by default for `domain in ("guard-security", "api-data")` or opt-in):
    1. Only mutate AST nodes inside **covered changed lines** (from M5, or changed hunks if M5 didn't run).
    2. Small, high-signal operator table only: comparison boundary flips (`<`↔`<=`, `>`↔`>=`, `==`↔`!=`), boolean flips (`and`↔`or`, `True`↔`False`, drop `not`), early-return / guard removal.
    3. Hard cap `max_mutants = 20` and total budget `<= 90s`.
    4. Report surviving mutants (`file:line`, `old -> new`) as `surface` items.
- **Anti-noise rules:** Always `surface`, never `block`. Group survivors by file and cap rendered summary to top 10 in the Proof Packet (full list in check-run body).

---

## M5. `meta-diff-coverage` — Diff-Scoped Branch Coverage

- **Plain English:** *"Did our tests actually run the new lines and `if`/`else`/`except` branches added in this PR?"*
- **Dimension / Fidelity:** `meta` / `unit`
- **Default Disposition:** **`surface`** (never blocks).
- **Inputs & Implementation:**
  1. Run Python tests covering the changed surface with branch coverage enabled (`coverage` / `pytest-cov`, producing JSON/XML coverage report), OR consume coverage emitted by the phase test run to avoid double execution.
  2. Intersect covered lines and arcs/branches with the added/modified executable lines of non-test Python files in `base..head`.
  3. Compute `executed_branches / total_changed_branches` and list uncovered changed lines/branches (`file:line`, branch kind such as `except` / `else`).
- **Note on dependencies:** Add `coverage` (or `pytest-cov`) to the `dev` dependency group in `pyproject.toml` if not already installed; degrade cleanly (`status="skipped"` with clear detail) in external repos that don't have a coverage tool configured rather than crashing.
- **Budget:** ~10–15% overhead when attached to existing test runs, or 10–30s on targeted tests.

---

## M6. Execution Integrity & CI Root of Trust

- **Plain English:** *"Did every blocking check actually run on this exact commit, cleanly, and match CI?"*
- **Dimension / Fidelity:** `meta` / `static`
- **Default Disposition:** **`block`** (deterministic, zero false positives).
- **Enforcement:**
  - Existing `head_evidence` checks ensure every `block` check-run in `VerificationPlan` matches `HEAD` SHA with a clean tree (no dirty-tree reuse, no stale SHA).
  - After `orchestra land` opens/updates the PR, `orchestra merge-evidence --phase <phase>` verifies GitHub Actions CI checks passed on that exact PR head SHA (the untamperable root of trust outside the agent's workspace).

---

## Calibration Matrix (Quick Reference)

| Meta-Verifier | `deliver` (`general`) | `deliver` (`api-data`) | `deliver` (`guard-security`) | `repair` | `refactor` |
|---|---|---|---|---|---|
| **M1** Trust-Surface / Policy | `surface` (unruled: `block`) | `surface` (unruled: `block`) | `surface` (unruled: `block`) | `surface` (unruled: `block`) | `surface` (unruled: `block`) |
| **M2** Test Churn & Hygiene | `surface` | `surface` | `surface` | `surface` | `surface` |
| **M3** Differential `base` Replay | `surface` | `surface` | `surface` | **`block`** | `surface` (inverted) |
| **M4** Hunk-Revert / Micro-Mutation | `surface` (hunk) | `surface` (hunk+mut) | `surface` (hunk+mut) | `surface` (hunk) | **skip** |
| **M5** Diff Branch Coverage | `surface` | `surface` | `surface` | `surface` | `surface` |
| **M6** HEAD & CI Integrity | **`block`** | **`block`** | **`block`** | **`block`** | **`block`** |

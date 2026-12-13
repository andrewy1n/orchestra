## Contract

### Requirements

- **R1:** A shared `orchestra.tuner.meta` layer gives every meta-verifier diff-only inputs (`base..head` changed files, added lines, hunks, base-revision worktree helper) and a calibrated context (`kind`, `domain`, `base`, `head`). `levels run` and `levels start --phase` run a check that names a builtin plugin and has no command in-process, pass it that context, enforce the check timeout, and store the plugin's structured JSON output as the check-run body.
- **R2:** `meta-trust-surface` lists changed trust-surface paths (patterns read from `base`, `orchestra.toml` always included) and fails only on unruled suppressions or weakened `[tool.basedpyright]` / `[tool.ruff]` policy. The comparison logic lives in a library module shared with `scripts/check_lint_config.py`.
- **R3:** `meta-test-churn` reports deleted or renamed test functions and classes, new skip/xfail markers, assertion-less new test functions, and mock-heavy new tests. Helpers named `assert_*` or `_assert_*` count as assertions.
- **R4:** `meta-base-replay` overlays only the added or modified test files onto a detached worktree at `merge-base(base, HEAD)`, runs them with `verify.unit.runner` under a hard timeout (default 120s), and classifies each test as `assertion_failed_on_base`, `error_on_base` or `passed_on_base`. Calibration: `repair` fails when every new or changed test passes on base; `deliver` surfaces tests that pass on base; `refactor` inverts. No test diff passes with `no test diff`. The worktree is always removed.
- **R5:** `meta-diff-coverage` computes branch coverage of changed executable lines in non-test Python files, lists uncovered `file:line` with branch kind, and returns `skip` with a clear reason when no coverage tool is available.
- **R6:** `meta-sensitivity` reverts one source hunk at a time (max 15, control-flow hunks first, comment, docstring, import and annotation-only hunks skipped) and runs targeted tests, labelling each hunk `noticed`, `not_noticed` or `inconclusive`. For `domain` in `guard-security` or `api-data` it also runs AST micro-mutations (max 20 mutants, 90s budget) on changed lines. It skips on `refactor`, never blocks, and groups survivors by file.
- **R7:** The five plugins are registered under `orchestra.tuner.verify` and `orchestra.plugin_config`, declared as `meta` checks in `orchestra.toml` with the dispositions of the calibration matrix, bound to `phase-verify`, and their results show in the Verification Plan, the Proof Packet and the Reviewer brief.
- **R8:** M6 holds. A test proves that a `block` obligation with a stale-SHA or dirty-tree check-run is not satisfied by `head_evidence`, and that `merge-evidence` reads CI at the PR head SHA. `README.md`, `CONCEPTS.md`, `DESIGN.md` and `AGENTS.md` describe the meta-verifiers.

### Proof intent

- R1: tests in `tests/tuner/` build a temp git repo with a `base..head` diff and assert the diff helpers; a `tests/conductor/` test runs a plugin check through `run_trigger` and asserts the context, timeout result and recorded body.
- R2: tests assert surfaced trust-surface paths from `base` patterns, a bare `# noqa` and a weakened `typeCheckingMode` fail, a ruled `# pyright: ignore[rule]` passes, and `scripts/check_lint_config.py --base` keeps its exit codes.
- R3: tests assert each payload list on a temp repo diff, including the `assert_` helper false-positive case.
- R4: tests run the real unit runner in a temp repo: a test that fails on base, a test that errors on base (new API), a test that passes on base; verdict per kind; worktree removed after an exception.
- R5: tests with a temp repo and `coverage` assert covered and uncovered branches; a no-tool environment returns `skip`.
- R6: tests assert hunk labels, skipped hunk classes, hunk and mutant caps, budget stop, `refactor` skip, and survivor grouping.
- R7: a registry test lists the five ids; a `resolve_verification_plan` test shows each in the plan; `orchestra levels parity` and `canon validate` pass; Proof Packet and Reviewer brief tests show their detail lines.
- R8: tests for `head_evidence` and `merge-evidence` behavior; docs lint (`grep` for the five ids) in the reviewer pass.

### Non-goals

- No local hooks and no task-level red-first gating.
- No change to the `block | surface | advise` semantics or to `resolve_verification_plan` structure; `meta-base-replay` escalation already lives there.
- No full-repo mutation testing and no non-Python mutation operators.
- No change to the CI workflow beyond what `orchestra levels parity` requires.

## Implementation Plan

### Touchpoints

- `orchestra/tuner/meta/` (new: `diff.py`, `worktree.py`, `output.py`, one module per plugin)
- `orchestra/tuner/plugins/api.py` (`PluginContext` gains `kind`, `domain`)
- `orchestra/conductor/verification/levels/runner.py`, `job.py`, `worker.py`; `orchestra/conductor/cli/levels_commands.py`
- `orchestra/tuner/authoring/audit.py`, `lint.py` (reuse; extract shared helpers only)
- `scripts/check_lint_config.py`
- `orchestra/conductor/landing/proof.py`, `orchestra/conductor/verification/review/review_brief.py` (detail lines only)
- `pyproject.toml`, `uv.lock`, `orchestra.toml`
- `README.md`, `CONCEPTS.md`, `DESIGN.md`, `AGENTS.md`
- `tests/tuner/`, `tests/conductor/`

### Local decisions

- Plugins run in-process through the levels runner. The command-only runner marks a plugin check without a command as `fail`; builtin non-input plugins now run through `BuiltinPlugin.run`. Input kinds (`review`, `human`) keep `awaiting-input`.
- Calibration comes from the effort `kind` and blueprint `domain`, resolved once in `levels start --phase`, written to `request.json`, and passed to `run_trigger`. Without `--phase`, defaults are `deliver` and `general`.
- Check dispositions in `orchestra.toml`: `meta-trust-surface` is `block` (the verdict fails only on unruled suppressions and weakenings; trust-surface hits already surface as `trust:*` obligations), the other four are `surface`. `plan.py` already escalates `meta-base-replay` to `block` on `repair`.
- A plugin verdict of `fail` on a `surface` check is surfaced, never blocking, because the level gate for a `surface` check is advise.
- Every plugin returns `skip` with a reason for an empty diff in its scope. Plugin errors return `error`, not `pass`.
- `coverage` joins the `dev` dependency group; the plugin degrades to `skip` when it is absent in an external repo. `uv.lock` is regenerated with `uv lock`.
- Shared lint-policy comparison moves to `orchestra/tuner/meta/policy.py`. The script imports it when run from a checkout and keeps its CLI.
- Subprocess and git calls go through `CliTool` and `Git`.

### Risks and open questions

- `scripts/check_lint_config.py` runs in CI with bare `python3`. Keep it importable without installing orchestra, or leave a thin copy-free wrapper that adds the repo root to `sys.path`.
- Wiring the checks into `[levels.phase]` changes `orchestra levels parity`; keep CI in agreement.
- `meta-base-replay` and `meta-sensitivity` add runtime to phase-verify; strict caps and timeouts bound it.

## Architecture Updates

none

# Verify shift-left (phase 64)

## Baseline (26 recent phases)

| Check | Runs | Median |
|---|---|---|
| phase-verify `test-orchestra` | 103 | 279 s |
| land `test-orchestra` | 65 | 256 s |
| phase-verify `meta-sensitivity` | 10 | 491 s |
| task-close `types` | 107 | 24 s |
| phase-verify `meta-diff-coverage` | 10 | 107 s |

About 4 phase-verify rounds per phase.

## Changes

1. **Task close runs impacted checks.** Run the tests that cover the changed files, plus `meta-trust-surface`, `meta-test-churn` and `meta-diff-coverage` on the task diff. Always run each test file that the task diff adds or changes, because the coverage map from `main` cannot know it.
2. **Cache by inputs.** Key each check result by check name, the check definition in `orchestra.toml`, the versions of the tools it runs, and a hash of the files in its scope. The files include the rule files that the check reads, such as `.semgrep/**`. Tool versions include Python and each tool that `uv.lock` does not pin. Skip a check whose key is unchanged. A changed input always re-runs it. A check whose tool version cannot be read always runs.
3. **Coverage map.** The `schedule` level rebuilds a per-test coverage map on `main`. Test selection reads it. A file missing from the map selects the full suite.
4. **Narrow `meta-sensitivity`.** Mutate changed lines only, and run the cases in parallel.
5. **Review the delta.** After a repair, the reviewer gets the repair diff and the earlier findings, not the whole phase.

## Guard rails

- `land` and CI always run the full suite. The cache and selection apply to task close and phase-verify only.
- The cache never crosses a change to `orchestra.toml`, `pyproject.toml` or `uv.lock`.

## Target

1 or fewer phase-verify rounds per phase, measured over the next 5 phases.

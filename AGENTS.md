# AGENTS.md

Orchestra runs product planning through verified code. See the [component map](README.md#components)
and the import contracts in [pyproject.toml](pyproject.toml) before moving code across packages.
`uv run lint-imports --no-cache` checks those contracts.

Update the relevant `AGENTS.md` in the same change when an instruction becomes inaccurate.
Keep each rule at the narrowest scope where it applies, and link to its source when it already lives elsewhere.

## Canon

- Write records through `canon`. Only the parent process writes the store: your
  session, or an `orchestra deliver` command. Subagents and agent jobs return evidence
  in their response text and do not call `canon`.
- Run `canon validate` before finishing and before pushing. Fix every error.
- Worktrees share `~/.canon/<repo-name>/canon.db`. Run `canon` from any worktree.
  Never commit database changes. Commit relevant changes to versioned metadata
  under `.canon/` with the code they affect. Run `canon backup` before database maintenance.
- Tests use temporary stores. Keep test writes away from the real store.

## Code

- Call external programs through `CliTool` from `orchestra.tools`. See
  [the subprocess allowlist](tests/guards/test_subprocess_rule.py) for existing exceptions.
- Comment only facts the code cannot show.
- Annotate all new code, including Python function and method parameters and return values.
  Avoid explicit `Any` and `typing.cast`. Narrow values instead.
  Each ignore comment must name the checker rule and give a factual reason in
  `# pyright: ignore[ruleName]`. See [basedpyright configuration](pyproject.toml).
- Use a fallback only when the product contract defines a substitute. Report
  required read failures as failures.
- Exercise the owning production API in regression tests. Mock only boundaries
  outside the behavior under test.

## Testing

- Run affected tests with `uv run pytest <files>`. Add
  `--confcutdir=tests/canon` or `--confcutdir=tests/tuner` for those trees.
- Put tests in their owning suite under `tests/`. Keep source-scanning guard tests
  in `tests/guards/`. When adding a suite, register its check and coverage batch
  in [orchestra.toml](orchestra.toml).
- Before you close a task, run `uv run basedpyright`, Ruff check
  (`uvx ruff@0.13.1 check .`), and Ruff format check (`uvx ruff@0.13.1 format --check .`).
  Apply formatting with `uvx ruff@0.13.1 format .`.
  Run `uv run lint-imports --no-cache` when an import crosses packages.
- After an automated fix, bulk replace, or rename, review `git diff --stat` and
  removed lines. Search the affected code and entry points for retired names and run affected tests.
- See [Testing](README.md#testing) for the phase checks and brief and reviewer checks.
  See [frontend instructions](dashboard/frontend/AGENTS.md) for dashboard UI work.
- See [Cursor Cloud setup](dashboard/frontend/README.md#cursor-cloud) for cloud development.

## Git

- Use short, imperative Conventional Commit subjects.
- Push a branch and open a PR. Never push to protected `main`.
- Wait for all CI checks to pass and obtain human approval before a squash merge
  with `gh pr merge --squash` to keep `main` linear. This applies to admins too.
- Edits to paths matching `[verification.trust_surface].paths` (loaded from `base`)
  are surfaced in Proof Packets and Reviewer briefs; CI on the PR head is the
  authoritative seal.
- The meta-verifier checks (`meta-trust-surface`, `meta-test-churn`, `meta-base-replay`,
  `meta-diff-coverage`, `meta-sensitivity`) run at `phase-verify` on `base..head`.
  `meta-trust-surface`, `meta-test-churn`, and `meta-diff-coverage` also run at task close
  on the task diff. `meta-base-replay`, `meta-diff-coverage`, and `meta-sensitivity`
  are `advise`: they report and do not block or start a repair round. Do not add local edit or commit hooks, or a task-level red-first gate,
  to enforce them. See [Meta-verifiers](README.md#meta-verifiers).
- Task close runs `test-impacted` using the coverage map. The check fails when the map is
  missing or too far behind `base`. Run `orchestra coverage-map fetch` first.
  `phase-verify` uses the full test checks. The check cache applies at task close
  and `phase-verify`. `land` and CI run the full suite. See [Testing](README.md#testing).
- `orchestra deliver run` starts, waits for and collects the delivery checks. Do not run
  them by hand during a delivery. During phase verification, read `run_id` and `worktree` from
  `<git-common-dir>/orchestra/deliver/<phase-slug>/levels.json` for `<run-id>` and
  `<phase-worktree>`. Inspect the detached run with
  `orchestra levels poll --run-id <run-id> --cwd <phase-worktree>` and cancel it with
  `orchestra levels cancel --run-id <run-id> --cwd <phase-worktree>`.
  See [Testing](README.md#testing).
- After a repair, the reviewer brief keeps the locked contract and replaces `## Phase diff`
  with the earlier blocking findings, the repair diff and the callers of changed modules.
  No repair widens the brief back to the full phase diff.
  On that review, a new blocking finding blocks only when it restates an earlier finding or
  cites a repair-diff line or an affected caller. Any other new finding becomes a
  `composer:idea` follow-up.
  See [Meta-verifiers](README.md#meta-verifiers).

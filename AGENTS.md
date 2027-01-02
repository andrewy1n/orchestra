# AGENTS.md

Orchestra runs product planning through verified code. See the [component map](ARCHITECTURE.md#components)
and the import contracts in [pyproject.toml](pyproject.toml) before moving code across packages.
`uv run lint-imports --no-cache` checks those contracts.

Update the relevant `AGENTS.md` in the same change when an instruction becomes inaccurate.
Keep each rule at the narrowest scope where it applies, and link to its source when it already lives elsewhere.

## Canon

- Write records through `canon`. Only the parent process writes the store: your
  session, `orchestra plan write`, or an `orchestra deliver` command. Subagents and
  agent jobs return evidence in their response text and do not call `canon`.
- Run `canon validate` before finishing and before pushing. Fix every error.
- Worktrees share `~/.canon/<repo-name>/canon.db`. Run `canon` from any worktree.
  Never commit database changes. Commit relevant changes to versioned metadata
  under `.canon/` with the code they affect. Run `canon backup` before database maintenance.
- Only `canon sync --migrate` changes the index schema of a remote store. Run it from `main`
  after a change to `_REFS_VERSION` merges.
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
  required read failures as failures. See the [repository review rules](docs/review-rules.toml).
- CI rejects a handler that hides a failure. A defined substitute needs a reason on
  the suppression. See [Fail-loud lint rules](docs/testing.md#fail-loud-lint-rules).
- Exercise the owning production API in regression tests. Mock only boundaries
  outside the behavior under test.

## Testing

- A delivery build, batch or fix job can start pytest only on 1 to 10 named test
  files or on a builder check. See [Testing](docs/testing.md#keeping-local-verification-responsive).
- Run affected tests with `uv run pytest -n auto <files>`, one run at a time. Add
  `--confcutdir=tests/canon` or `--confcutdir=tests/tuner` for those trees.
- Put tests in their owning suite under `tests/`. Keep source-scanning guard tests
  in `tests/guards/`. When adding a suite, register its check and coverage batch
  in [orchestra.toml](orchestra.toml).
- Outside a delivery, before you close a task, run `uv run basedpyright`, Ruff check
  (`uvx ruff@0.13.1 check .`), and Ruff format check (`uvx ruff@0.13.1 format --check .`).
  Apply formatting with `uvx ruff@0.13.1 format .`.
  Run `uv run lint-imports --no-cache` when an import crosses packages.
- After an automated fix, bulk replace, or rename, review `git diff --stat` and
  removed lines. Search the affected code and entry points for retired names and run affected tests.
- See [Testing](docs/testing.md) for the phase checks and brief and reviewer checks.
  See [frontend instructions](dashboard/frontend/AGENTS.md) for dashboard UI work.
- See [Cursor Cloud setup](dashboard/frontend/README.md#cursor-cloud) for cloud development.
  Cloud agents install `uv` when needed, use an existing Node 22, then install
  Python and frontend dependencies, the dashboard build, and Playwright
  Chromium from [`.cursor/environment.json`](.cursor/environment.json), which
  runs [`scripts/cloud-agent-setup.sh`](scripts/cloud-agent-setup.sh).

## Git

- Use short, imperative Conventional Commit subjects.
- Push a branch and open a PR. Never push to protected `main`.
- Wait for all required CI checks to pass and obtain human approval before merging
  into `main` in this repository. Use `orchestra deliver merge <phase> --head <sha>` for a
  phase or `gh pr merge --squash` for a standalone change. This applies to admins too.
- A phase pull request into `milestone/**` needs no human approval. Deliver merges it
  after the required checks pass (`[land] milestone = "auto"`). See
  [Milestone branches](docs/deliver.md#milestone-branches).
- Edits to paths matching `[verification.trust_surface].paths` (loaded from `base`)
  are surfaced in Proof Packets and Reviewer briefs; CI on the PR head is the
  authoritative seal.
- Do not add local edit or commit hooks, or a task-level red-first gate, to enforce the
  meta-verifier checks. See [Meta-verifiers](docs/verification.md#meta-verifiers).
- Run `orchestra coverage-map fetch` before a task close. `test-impacted` fails when the
  coverage map is missing or too far behind `base`.
- `orchestra deliver run` starts, waits for and collects the delivery checks, which include
  types and Ruff at task close. Do not run them by hand during a delivery.
  See [Testing](docs/testing.md#keeping-local-verification-responsive) to inspect or cancel a detached run.

# Testing

Run affected tests in the task worktree. For changes to
`orchestra/conductor/briefs/sections/` or the reviewer generator
(`python -m installer.agents --write`), run the behavior's contract tests,
`tests/skills/test_skill_portability.py`, `tests/conductor/briefs`, and
`tests/installer`. Run them before phase review.

Run the pinned Ruff lint and formatting checks locally:

```bash
uvx ruff@0.13.1 check .
uvx ruff@0.13.1 format --check .
```

Use `uvx ruff@0.13.1 format .` to format Python files.

Check import boundaries with:

```bash
uv run lint-imports --no-cache
```

The contracts in `pyproject.toml` are the boundary. They keep dependencies
pointing from the CLI and session hooks down through the read models to canon
and tools. A failing contract exits non-zero.
[tests/guards/test_boundaries.py](../tests/guards/test_boundaries.py) exercises the
contracts with a planted upward import and a planted dashboard import.

Run the full Python suite with these pytest commands. Canon and Tuner have
their own fixture boundaries.

```bash
uv run pytest -q -n auto --confcutdir=tests/canon tests/canon
uv run pytest -q -n auto tests/config
uv run pytest -q -n auto --confcutdir=tests/tuner tests/tuner
uv run pytest -q -n auto tests/guards
uv run pytest -q -n auto tests/conductor
uv run pytest -q -n auto tests/deliver
uv run pytest -q -n auto tests/skills
uv run pytest -q -n auto tests/stage
uv run pytest -q -n auto tests/score
uv run pytest -q -n auto tests/composer
uv run pytest -q -n auto tests/dashboard
uv run pytest -q -n auto tests/tools
uv run pytest -q -n auto tests/installer
uv run pytest -q -n auto tests/evals
uv run pytest -q -n auto tests/interfaces tests/boundary_failures tests/record_readers
uv run pytest -q -n auto tests/integration
uv run pytest -q -n auto tests/packaging
```

[tests/integration/test_profile_seeded_repos.py](../tests/integration/test_profile_seeded_repos.py) needs
`go`, `npm`, and `cargo` with `clippy` and `rustfmt` on `PATH`. It fails, and
does not skip, without them.

In a delivery, CI runs the full suite. See
[Where the full suite runs](verification.md#where-the-full-suite-runs). Outside a
delivery, run it when changing shared config, store code, or CLI entry points.

Build the dashboard frontend before running the dashboard suite and the packaging suite. The packaging suite builds
`dashboard/frontend/dist/index.html` when it is missing and fails only when that
build fails. CI runs the catalog's suites in parallel on PRs, pushes to `main` and
`phase/**`, and manually triggered runs. The split suite logs report total
pytest time and list test calls, fixture setups, and teardowns that take at
least one second.

For a before-and-after comparison, use the same test selection, Python version,
and worker count on the same machine.

## Keeping local verification responsive

[Levels](../orchestra/conductor/verification/levels/budget.py) runs **one dynamic
check at a time per host**, in the host lane, including the Python suites,
frontend tests, wheel smoke test, base replay, diff coverage and sensitivity.
Parallel deliveries
can still build, run static checks and review. A dynamic check takes the slot
after scope and reuse decisions and releases it after its last attempt.
Edit hooks retain their own short deadlines.

The CLI, detached workers and this repository's [direct pytest `-n auto`
runs](../tests/worker_budget.py) use the same OS lock on
`/tmp/orchestra-verification-v1`, independent of checkout, home or scratch
directory. The directory can persist. **Do not delete it** to clear a queue.
The kernel releases the lock when the owner exits.

A process that waits for a lane or holds it publishes a queue entry below the lane
when the lane is writable. The entry is a directory with a held OS lock and a JSON
file. A live entry names its check and, when known, its predicted time. The queue
forecast for a new arrival is the time left of the live holder plus the predicted
time of each live earlier waiter. An entry with no prediction counts the median of
its name's last ten hold times, or 120 seconds. An overdue holder counts 10 percent
of the time it has held the lane. A locked lane with no entry counts as a holder
with the default time. A dead entry counts zero. An unreadable entry or an entry
that cannot be written never stops or delays a run; the OS lock alone decides who
runs. A sandboxed job that cannot write the lane publishes no entry, and others
count it as a holder with the default time. The last ten hold times per name sit in
the lane and are written by the holder. A local check runner publishes the predicted
run time of its check in the entry, and its queue wait is the forecast at that time.

A direct `pytest -n auto` run is small when it names 1 to 10 test files or test
nodes and no directory. A small run uses the small lane, `small/` inside the lock
directory. It does not wait for the host lane. It gets at most 2 workers. One
small run uses the small lane at a time. A run with no path, with a directory,
with a path that is not a file, or with more than 10 paths uses the host lane.
A run that a check starts uses the host slot of that check and its worker count.

A build, batch or fix job of a delivery can start pytest on 1 to 10 test files
or test nodes, or on the paths of a `[deliver].builder_checks` command. Pytest
refuses any other run with a usage error before it collects tests. The driver
passes the builder paths in `ORCHESTRA_JOB_PYTEST_PATHS`. Repair, resolve and
review jobs, check levels and your shell have no such limit.

A process of an agent job that waits for either lane moves the job deadline. See
[`job_timeout_s`](deliver.md#delivery-previews). Processes in separate
mount namespaces need the same local directory mounted at
`ORCHESTRA_VERIFICATION_LOCK_DIR` to coordinate. An inaccessible lock fails
the check rather than running unbudgeted.

Levels requests half the available CPUs (rounded down, minimum one) for
automatic pytest workers. Set `PYTEST_XDIST_AUTO_NUM_WORKERS=4` to request
fewer. Child test runners inherit admission instead of queuing behind
themselves. The lock coordinates cooperating processes. Explicit worker
counts and tools launched outside levels can still use more CPU and disk.

`orchestra deliver run` owns delivery verification. It starts each check
level, waits for it, and collects the result. Do not start or collect levels
by hand during a delivery. While detached phase verification is running,
open `<git-common-dir>/orchestra/deliver/<phase-slug>/levels.json`. Get
`<git-common-dir>` with `git rev-parse --path-format=absolute --git-common-dir`.
Use the file's `run_id` and `worktree` values for `<run-id>` and
`<phase-worktree>`. The driver removes the file when the run finishes.

Run `orchestra levels poll --run-id <run-id> --cwd <phase-worktree>` to inspect
the run. It reports `state: running` with `queued_check` while the check waits
for the slot. Use `orchestra levels cancel --run-id <run-id> --cwd <phase-worktree>`
to cancel it. Waiting adds to elapsed delivery time. Check timeouts and level
execution budgets exclude it. Results report `queue_s` separately from
`duration_s` when a check waited.

Pytest removes passing tests' temporary directories. On Linux, when an
executable tmpfs has enough free space **and** the host has spare memory,
use a private `TMPDIR` for disposable test data. Do not move the real Canon
store there. Check free space first. A full tmpfs can fail tests or force
swapping. Limit Git discovery inside the scratch directory so a test outside
a repository doesn't get an extra mount-boundary error line.

```bash
(
  scratch=$(mktemp -d /dev/shm/orchestra.XXXXXX) || exit 1
  trap 'rm -rf -- "$scratch"' EXIT
  export TMPDIR="$scratch" GIT_CEILING_DIRECTORIES="$scratch"
  /usr/bin/time -f 'wall=%e user=%U sys=%S outputs=%O' \
    uv run pytest -q -p no:cacheprovider \
    tests/boundary_failures/test_record_route_failures.py -k every_route_names
)
```

For a disk baseline, create the scratch directory with `mktemp -d` instead.
Compare the median of at least three runs, checking test counts and results as well as wall time,
CPU seconds (user + system) and filesystem output blocks. Compare idle runs
separately from concurrent ones. Use `orchestra levels stats` for per-check
history. Investigate regressions with `--durations=20` before raising limits.
Use the in-process `cli` fixture for setup, `run_cli` for process-boundary
tests, and independent copies of a seeded store for destructive cases.

For a speedup target, divide the measured time by the target factor and
compare that budget with the longest unavoidable wait **in each sequential
group**. For example, [Canon](../tests/canon/test_ops_per_task.py) sleeps 1.1 s
to order records, [Tuner](../tests/tuner/test_meta_base_replay.py) exercises a
1 s timeout, and [Orchestra](../tests/conductor/test_edit_runner.py) exhausts a
3 s shared budget. Those waits need at least 5.1 s in serial check order,
even with unlimited workers.

On 2026-12-12, before the catalog split, the median sum of passing Python
suite durations was 302.39 s (20 recent phase heads). A 100× improvement would
require 3.02 s. Including the five meta-checks brought the median to 640.47 s.
A 6.40 s budget would leave only 1.30 s for everything beyond
those waits. To recompute these local measurements, run
`canon list --type tuner:check-run --where payload.trigger=phase-verify --full --format ndjson`.
Group by phase and revision, keep heads with one timed record per automated
check and three passing suites, and take the latest 20 by recording time.
Changing the timing tests or the check schedule changes the bound. Keep
real timeout coverage and measure meta-checks separately.

## Regression tests

During planning, identify the failure each requirement's test should catch.
Reuse an existing test when it covers that failure. Extend its cases when the
owning API has a coverage gap.

Cover distinct rule outcomes and edge cases through the owning production
API. For example, test the full phase-gate decision matrix at its
owner and verify that a missing term blocks landing through the
real landing path. Add integration cases when the caller can fail in a
distinct way. Use browser and installed-package tests for behavior that
depends on those environments.

For a repair, the regression case must fail on the bug and pass with the fix.
Delivery proves this for each repair that a phase links: at `phase-verify` it runs the
test of the repair at the head and at `base`. The `base` run uses the test files of the
head and the product code of `base`. See [Repair proof](verification.md#repair-proof).
`meta-base-replay` still reports on all new and changed tests when you run it by hand.
No local hook, level or task-level gate requires a red run first.
A parametrized test names its case, because the test ID must select one case.
In review, ask what could break while the existing tests still pass
and why the proposed test needs its chosen entry point.

## Type check

Run `uv run basedpyright` to check the paths and rules in
[`pyproject.toml`](../pyproject.toml). CI runs the same command in the `types` job.

## Semgrep

Semgrep checks security patterns and Orchestra design rules. CI pins the
engine to 1.186.0 and loads only checked-in rules. Findings in
`.semgrep/blocking/` and `.semgrep/vendor/secrets.yml` fail CI. Scan errors
fail the scan.

The contract is:

- Run external programs through `CliTool`. `tests/guards/test_subprocess_rule.py`
  enforces the import boundary and its existing execution-code exceptions.
  The process rule also checks direct `os` and `asyncio` execution calls
  outside `orchestra/tools/` in product code and scripts.
  The dashboard launcher uses a specific exception to replace its process
  and retain its PID for signal handling.
- Keep data separate from shell syntax. The shell rules flag shell calls
  and formatted command strings. Verification command runners intentionally
  execute shell programs and have specific exceptions.
  In product code, `os.system`, `os.popen`, and
  `asyncio.create_subprocess_shell` match both `orchestra.process-boundary`
  and `orchestra.shell-true`. An accepted exception must satisfy both
  requirements and name both rule IDs in its `nosemgrep` annotation.
- Select product plugins through `orchestra.canon.extensions.resolve_plugin`.
  The import rule covers composer, conductor, tuner, and the plugin catalog.
  Normal imports remain allowed. Test discovery, eval discovery, and installer
  adapters are outside this rule's scope.
- Do not use pickle, dill, shelve, or marshal readers, or unsafe YAML loaders,
  without a reviewed exception. These API checks do not establish input trust.
- Do not commit credentials. The 52-rule secrets snapshot includes its source,
  retrieval date, checksum, and license under `.semgrep/vendor/`.
  The Slack placeholder uses a YAML Unicode escape to avoid a push-protection
  false positive. The upstream, vendored, and parsed-rule checksums are recorded.
- Treat operations as required unless their product contract permits failure.
  Report required failures and stop dependent actions. Use a substitute only
  when the contract defines it. `tests/guards/test_domain_except_guard.py` requires
  each domain handler that does not end in `raise`, and each call to
  `contextlib.suppress`, to have an entry in
  `tests/guards/domain_except.toml`. An entry that catches a store, record
  shape, or broad error names its heading in
  [failure contracts](guides/failure-contracts.md).

### Fail-loud lint rules

CI rejects a handler that hides a failure. Fix the handler first: raise an error
that names the path or cause, or record the failure where the operator sees it.

| Check | Rejects |
| --- | --- |
| Ruff `BLE001`, `S110`, `S112`, `TRY002`, `TRY201`, `TRY203`, `TRY400`, `TRY401` | blind excepts, silent `pass` or `continue`, weak raise and log forms |
| Semgrep `orchestra.fail-loud-except` | a handler in `orchestra/`, `dashboard/` or `installer/` that only passes, continues or returns a placeholder |
| Semgrep `orchestra.fail-loud-suppress` | `contextlib.suppress` in the same folders |
| Biome plugin [`fail-loud.grit`](../dashboard/frontend/lint/fail-loud.grit) | a frontend `catch` that is empty or only returns a placeholder |

A placeholder is `None`, `False`, `0`, an empty value, an empty constructor or a
name that says default, fallback or empty. Ruff reports `SIM105`, which would
rewrite `try`/`except`/`pass` into `contextlib.suppress`.

When the product contract defines the substitute, suppress the rule and give the
reason. A suppression without a reason fails.

- Python: `# nosemgrep: orchestra.fail-loud-except -- <reason>` on the `except`
  line or the line above it. For Ruff, `# noqa: BLE001 -- <reason>`.
  [`check_suppression_reasons.py`](../scripts/check_suppression_reasons.py)
  checks both.
- Frontend: `// biome-ignore lint/plugin: <reason>` on the last line of the `try`
  block, or above the statement that calls `.catch`. Biome requires the reason.

These checks read syntax. They do not find a default that a handler assigns and
the code returns later.

Session baseline files are optional. If a baseline write fails, the hook
reports the failure on stderr and continues with the handoff. Without a
baseline, the session-end hook checks all store errors. Session start saves the
store change token and current errors, refreshing a per-store validation snapshot
when available. Session end validates records affected since that token and falls
back to full validation when the token is unusable. Evidence observation
writes through `maybe_record_*` are also optional: failures are reported on
stderr and never change the verification verdict. Strict observation writes
and binding reads raise on invalid stores. With no configured store,
observation writes return `None` and binding reads return `[]`, without a
warning. An explicitly selected store that is missing its configuration is
an error. Tests enforce these behaviors with temporary stores.

Run the blocking scan locally:

```bash
docker run --rm -v "${PWD}:/src" -w /src \
  semgrep/semgrep:1.186.0@sha256:6e1b04340e60e910fbb4ddbf3c857ab0918f064417ad5ac530014ccb3cf8c8f1 \
  semgrep scan --metrics=off --disable-version-check --error --strict \
  --config .semgrep/blocking --config .semgrep/vendor/secrets.yml
```

Without Docker, use `uvx semgrep@1.186.0 scan` with the same options.
CI tests the custom rules first:

```bash
uvx semgrep@1.186.0 scan --metrics=off --disable-version-check --strict --test \
  --config .semgrep/blocking .semgrep/tests/blocking
uvx semgrep@1.186.0 scan --metrics=off --disable-version-check --strict --test \
  --config .semgrep/vendor .semgrep/tests/vendor
```

Each custom rule needs forbidden and allowed examples under `.semgrep/tests/`.
Use `ruleid` and `ok` annotations to assert findings. Rule fixtures contain
intentional violations, so normal scans exclude `.semgrep/`; application tests
remain scanned. A blocking exception needs a rule-specific `nosemgrep` comment
on or immediately above the flagged statement. State the condition that makes
the exception acceptable. Existing code gets no automatic exception. Review
secrets-rule snapshot updates as code changes and update `snapshot.lock`.
These syntax checks can miss aliases and code built from strings. A clean
scan does not prove that the program is secure.

## Wheel check

Run `npm ci && npm run build` in `dashboard/frontend`, then run
`uv run python scripts/wheel_smoke.py` to build the wheel and smoke-test the
install. The script copies `dashboard/frontend/dist` into the wheel and
checks that the installed server answers `GET /` with the built
`index.html`. The default smoke run also checks that the checkout's Git status
stays the same. Pass `--dist PATH` to use another build directory. The
`wheel` job builds the frontend, then runs the same command.

## Dependency audit

`.github/workflows/dependency-audit.yml` audits the locked Python packages and
the locked frontend packages each day and on request. It reports findings and
does not block a merge. Run the same commands locally:

```bash
uv audit --locked --preview-features audit
```

```bash
cd dashboard/frontend
npm audit --package-lock-only
```

The `semgrep` job is a required status check for `main`. Shared check commands
follow the [parity rule](verification.md#verification-checks).

## Turso replica stress test

Run `uv run pytest -n auto -rP tests/integration/test_replica_stress.py` to
exercise the pinned native `libsql` client against a local SQLite primary. The
test requires loopback access and uses separate processes for the primary, four
writers, four readers, and repeated sync. It checks the replica and primary
against the reported writes and prints read and write lock-wait percentiles.
Another process holds the write lock of the replica database when the load
starts. The unlocked run must encounter a replica error.

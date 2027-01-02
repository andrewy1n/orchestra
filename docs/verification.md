# Verification

## Verification checks

The [check catalog](../orchestra.toml) has a Python check for each subsystem,
with shared checks for architecture guards and interface contracts. The
`phase` level uses each check's scope to select suites for the branch diff.
PR CI runs the full set. Land runs only static checks, because `phase-verify` and
CI already run the suites. The `scheduled` level runs the split suites. The
`scheduled-coverage` level rebuilds the coverage map in a parallel CI job. At `task-close`, the `task` level runs static
checks, `test-impacted`, and meta-verifiers on the task diff.

The `frontend-e2e` check runs after the frontend build and Playwright Chromium
installation at phase verification. The `canon-validate` check runs at
phase verification against the repository's bound store. It opens that store read-only.
CI runners lack that store.

`test-impacted` reads the coverage map and runs the test files that cover each
changed or deleted source file, plus each test file the task diff or the phase branch adds
or changes. It also runs the guard tests named by `[verify.test-impacted].always`
(`tests/guards/**` and `tests/deliver/test_deliver_guard.py`). Those tests read source as text,
so coverage never records the link. Selected files run in separate `pytest -n auto`
calls, one per coverage-map batch `--confcutdir` and per `conftest.py` directory
that would collide in one process.

### Blueprint proofs

For a blueprint at `template_version` 2 or later, each `### Proof intent` line names
a test file, a check ID from `[checks]`, or a command whose program a configured
check uses. `[verification].test_paths` holds the repository-relative patterns that
match a test file proof. Its default is `["tests/**/*.py"]`. The patterns use the
same language as work-item `touches`. A value that is not a non-empty list of valid
patterns raises `ProjectConfigError` that names `verification.test_paths`.

### Selection rules

`test-impacted` never runs the full suite. A test path in the map that no longer
exists is skipped, and the other mapped tests run. These cases select tests by
another rule. Each one is a reduced case.

| Changed path | Selected tests |
|---|---|
| A new, deleted or unmapped file inside a `source_roots` directory, or an unmapped Python file | The tests that name it, or cover a file that names it. The search also follows the files that the change adds. |
| The same, when no test is found | The tests of the mapped files that are direct children of the nearest parent directory. `__init__.py` does not count. The search stops at the source root. A file outside each source root has no such step. |
| `orchestra.toml`, `pyproject.toml`, `uv.lock`, or a `conftest.py` at the repository root or directly in a test root | The test files that match `suite_wide`. |
| Another `conftest.py` | The test files below its directory. |
| An unmapped file below a test root that is not Python | The test files in its directory. Else the test files of its coverage-map batch. Else, outside each batch, the test files that name the file or its directory. |

Changed tests and the `always` patterns run in every case. A file that selects no
test does not fail the check.

The check output lists the selected files in `files`. It lists each reduced case
in `reduced`, with the path, the reason and the number of tests. The summary says
that the selection is reduced, names each path that is not covered, and names the
place of the full suite.

### Runs after a repair

The output also holds `merge_base`, `definition_digest` (the check definition
and the policy files), `failed_files` and `not_run_files`. At `phase-verify`,
the check starts from the latest phase result at a revision that the head
descends from. It selects the tests that the later changes affect, the failed
files and the files that did not run. The map cannot tell what a test that the
phase adds or changes loads. All of these tests run again when a later change is
a Python file other than a test, a file in a `source_roots` directory, or a
data file below a test root. After another change, such a test runs when it names
the changed file. `earlier` names that revision and its check-run.

This selection does not follow a dependency that the phase added and the map does not
know. For example, existing tests of a caller do not run again when the phase added the
import of the repaired module. The full suite, in CI or local, finds such a failure.

The check selects the tests for the whole phase diff when no such result exists,
when the result lacks these lists, or when the merge base, the check definition
or a policy file differs.

The check fails, and names `orchestra coverage-map fetch`, when the map is missing or
malformed, or when its commit is more than `max_map_age_days` behind the tip of `base`.
A quiet `base` never ages the map. The check also fails when the `base` branch does not
resolve locally, or when the map's commit is not in the clone.

`[verify.test-impacted]` holds these required keys. None has a default.

- `base`: the branch that the map is built on and that the phase branches from.
- `source_roots`: the directories whose non-Python files the code loads at run
  time, such as package data. `tests/` is not a source root.
- `full_suite`: the command checks of the full suite. `[verification].full_suite`
  moves these suites. See [Where the full suite runs](#where-the-full-suite-runs).
- `max_map_age_days`: how far behind the tip of `base` the map's commit may be.
- `batches`: the pytest argument lists that `coverage-map build` runs, one per suite.

The optional `always` list holds globs for test files that run on every impacted check.
The optional `suite_wide` list holds globs for the test files that a suite-wide
change selects. This repository lists the config tests and the catalog tests.

## Where the full suite runs

Set the mode with one line in `orchestra.toml`:

```toml
[verification]
full_suite = "ci"   # or "local"
```

| Mode | Phase verification |
|---|---|
| `"ci"` | Runs a blocking `test-impacted` in place of the suites in `[verify.test-impacted].full_suite`. It keeps each other check. CI runs the suites. |
| `"local"` | Runs the checks of its levels. |
| not set | The same as `"local"`, without the config rule of `local`. |

`ci` needs `[merge_evidence]`, a check named `test-impacted`, and each listed
suite in `[ci].checks`. `local` needs each listed suite in a `phase-verify`
level. A standing constraint that is bound to a listed suite cannot pass in `ci`
mode. Bind it to a check that phase verification selects.

This repository sets `ci`.

`orchestra coverage-map build --out <path>` writes a file-level map. Each source file names
the test files that execute it, and the map records the commit it was built at.
The `scheduled-coverage` level runs that build, and its job in the scheduled workflow
uploads the map.
`orchestra coverage-map fetch` uses `gh` to store the newest map from the latest
successful run of the `schedule` workflow in `[ci.workflows]`, on the `base` branch.
`deliver` fetches that map at the start of a phase when the stored map is missing
or stale. It refuses to start when the map is still missing or stale after the fetch. Fetch
stores the map as `coverage-map.json` beside the canon store. Selection reads that file.
Fetch refuses a malformed map. It keeps the stored map when that map's commit is a
descendant of the fetched map's commit.

`test-times.json` sits beside the coverage map and stores local and CI seconds for each
test file separately, plus machine speed samples. A local `test-impacted` run replaces
the local seconds of each file named by its JUnit reports. An estimate uses local seconds
first, then CI seconds, then one second for an unknown file. A malformed times file makes
the estimate unavailable with a reason that names the file; the check still runs locally
and keeps its verdict. Machine speed is the median of the last 20 ratios of real time to
unscaled time. With no sample it is 1.0. Unscaled time is the sum of the file seconds
divided by the worker count.

`orchestra test-times seed --log <path>` fills CI seconds from a saved CI log and machine
speed from recorded check-runs. The log can be plain pytest `--durations` output or `gh run
view --log` output. Each file in the log gets the sum of its setup, call and teardown
seconds. Speed samples come from passed `test-impacted` check-runs that were not reused;
the seed reads their selected files from the check-run body and their real time from
`duration_s`. The check-run body may name its worker count; otherwise the seed uses the
log's xdist worker count, or the automatic worker limit. A second run with the same input
gives the same file. A missing log, or a log with no duration line, exits non-zero with
the path and leaves the times file unchanged. A local run that no timeout or cancel
stopped also appends its JUnit seconds and one speed sample.

### Check runners

`test-impacted` selects its tests before it takes the host slot. It then runs the selected
groups through a check runner plugin in the `conductor.check_runner` scope. A runner
implements `estimate`, `start`, `poll`, `collect`, and `cancel`. A failed test is a runner
report. A runner fault in estimate, start, poll or collect drops that runner for the
attempt; the router estimates the other runners again and starts the next one. When every
runner in the pool faults, the check fails and its reason names each runner and its
cause. A timeout of the check is final. After a runner returns a test report, later
attempts of that check use only that runner. All runners of one attempt share the check
time limit.

Configure runners and the route in `[verification.runners]` and `[verification.routing]`.
Both tables merge from `orchestra.toml` and `orchestra.local.toml`, and the machine values
win. Without either table the pool is the built-in `local` runner. A machine-local file
can set both tables; the docs show both for `orchestra.local.toml`:

```toml
[verification.runners.remote]
adapter = "github-actions"
[verification.runners.remote.config]
workflow = ".github/workflows/remote-checks.yml"
secrets_scan = [
  "uvx", "semgrep@1.186.0", "scan", "--metrics=off", "--disable-version-check",
  "--error", "--strict", "--config", "{root}/.semgrep/vendor/secrets.yml",
  "--max-target-bytes", "0", ".",
]
overhead_s = 90
workers = 4
max_groups = 8

[verification.routing]
pool = ["local", "remote"]
policy = "fastest"
prefer_remote_within = "5m"
```

Each runner table has the required text `adapter` and an optional `config` table that the
adapter's plugin config shape checks. The name `local` always selects the built-in
`local` adapter. The built-in `github-actions` adapter runs the selected test groups on
GitHub Actions. `[verification.routing]` takes `pool`, an ordered list of runner names
with default `["local"]`; `policy`, `"fastest"` or `"preference"` with default
`"preference"`; and `prefer_remote_within`, a positive integer with `s`, `m`, `h` or `d`
and no default. `prefer_remote_within` is valid only with the policy `fastest`.

The `github-actions` adapter config has the required text `workflow` and the required
`secrets_scan` argument list. It also takes these optional keys:

| Key | Default | Meaning |
|---|---|---|
| `remote` | `origin` | Git remote for the temporary branch |
| `repository` | none | GitHub `owner/repository`, passed as `gh -R` |
| `max_groups` | `8` | Maximum number of GitHub Actions jobs |
| `workers` | `4` | Pytest worker count used by the estimate |
| `overhead_s` | `90` | Fixed remote overhead in seconds |

`secrets_scan` runs before each push with `{root}` replaced by the worktree. The adapter
exports every file version and every commit message that the push adds to the remote,
including a version that a later commit removed, into passes outside the repository. Each
pass also gets the root dotfiles of the task commit, and the first pass gets the commit
messages in a text file. Each pass runs the scan command in its export directory. A
nonzero scan exit, a scan that cannot run, or an empty list is a runner fault. The cause
names the exit code and holds no scan output; the output goes to the live check log only.
Use Semgrep with the blocking `.semgrep/vendor/secrets.yml` rules as shown above; the
rules catch known secret patterns only.

The adapter makes one extra commit on top of the task commit with the same tree, whose
message holds the job groups as JSON, and points the temporary branch
`orchestra-remote/<unix time>-<random>` at it. It dispatches
`.github/workflows/remote-checks.yml` at that branch with the group numbers. The run is
public to everyone who can read the repository. The temporary commit stays readable by
its hash after the branch is removed. The workflow checks out the branch, moves to the
parent task commit so tests see the task commit as `HEAD`, and each job uploads its
result artifact. The workflow token reads only repository contents, runs with no secret
and writes no Actions cache.

The adapter polls GitHub every ten seconds, accepts a few failed requests in a row, and
treats a run that does not start within five minutes as a fault. A failed push, failed
dispatch, cancelled run, failed job, exit code of 128 or more from a remote group, and a
missing or incomplete result are runner faults that name the cause. A remote result keeps
its verdict when its times cannot be stored.

Each start deletes temporary branches of this adapter older than six hours. After success,
test failure, fault, timeout or cancel, the adapter deletes its own branch; cancel,
timeout and a fault also cancel a run that has not finished. It never deletes another
branch. A branch that cannot be deleted does not change the check result, and a later
start deletes it.

The remote estimate makes no network call. It is `overhead_s` plus the slowest group
time, where a group time is the sum of its file seconds divided by `workers`. A file uses
its CI seconds when they are at least its local seconds, then 2.5 times its local
seconds, then one second. The group count is the predicted test time divided by one
minute, rounded up, at most `max_groups`, and no more than the selected file count. Files
go to the group with the least time, longest file first. The workflow keeps each selected
group's pytest options, including `--confcutdir` and `-n auto`. A complete remote run
replaces the CI seconds of each file named by its JUnit reports and leaves local seconds
and machine speed as they are. A malformed times file makes the estimate unavailable with
a reason that names the file.

Reinstall Orchestra after an update: plugin ids, entry points and config shapes are read
from installed distribution metadata. An older installed Orchestra rejects
`orchestra.local.toml` with the `github-actions` adapter or a pool of two runners.

`fastest` chooses the smallest sum of predicted queue and run time. With
`prefer_remote_within`, a remote runner also wins when its predicted finish is at most
that much later than the best finish; when several remote runners are inside that limit,
the one with the earliest predicted finish wins. `preference` chooses the first runner in
pool order that has an estimate. A tie keeps pool order. A runner without an estimate
comes after each runner that has one, in pool order. An unknown adapter, an invalid
adapter config, an unknown key, an undefined pool name, a runner named twice in the pool,
an invalid policy, an invalid duration, or `prefer_remote_within` with `preference`
raises `ProjectConfigError` with the full key name. `deliver start` refuses it. Each run
that selects `test-impacted`, at task close, at phase verification, or from
`orchestra levels run`, refuses it before a test runs.

A routed `test-impacted` check-run stores `runner`, `predicted_queue_s`,
`predicted_run_s`, `queue_s`, and `run_s` beside `duration_s`; these describe the runner
that gave the report. The estimate uses the local seconds first, then CI seconds, then
one second, divided by the worker count and multiplied by machine speed. Its queue wait
is the queue forecast and zero while a parent process holds the slot. The check output
holds a `routing` list with one entry for each runner that was considered: `runner`, its
`predicted_queue_s` and `predicted_run_s` or `reason` for no estimate, and `fault` when
it faulted. The entry that ran also holds `address` for a remote run. If the chosen
runner has no estimate, both predicted fields are omitted and `estimate_error` names the
reason. Any other check that waited for the slot stores `queue_s`.

A check opts into the cache with `cache = true`. At `task-close` and
`phase-verify`, an unchanged key skips the check. The recorded run is a pass
with `reused_from` set to that earlier run. The key is the check name, the
check definition in `orchestra.toml` (command or plugin, cwd, timeout, scope,
`inputs`, and `tools`), the Python version, the `--version` of each tool in
`tools`, the blobs of `orchestra.toml`, `pyproject.toml`, and `uv.lock`, and a
hash of the files matching `inputs`.
With no `inputs`, that hash covers the whole tracked tree. A plugin check also
includes the resolved base commit and the head tree. For `test-impacted`, the
base commit is the merge base of the head and its own base branch. A changed definition,
input, policy file, or tool version re-runs the check. A tool that fails to
print a version makes the check run. The lookup uses a passing, non-flaky
check-run of the same phase, check, and trigger. `test-impacted` is the one
exception: `phase-verify` also reads its task-close runs. A reused run keeps the
stored output of the original.

`orchestra levels parity` fails when CI has no run line for a command check of a
`land` level or of `[ci] checks`. List each check that CI must run and land does not
in `[ci] checks`.

When every work item is done, `deliver` runs the checks bound to
`phase-verify` — agents must not waive them; a human changes `[checks]` and
`[levels]` in `orchestra.toml` instead.

`[checks.<id>]` fields:

| Field | Values | Behavior |
|---|---|---|
| `kind` | `static`, `dynamic`, `review`, `human` | What the check proves |
| `command` or `plugin` | string | Exactly one. A command runs in a shell. A plugin names an installed `tuner.verify` plugin |
| `cwd` | path | Directory the command runs in, relative to the repo root |
| `timeout` | seconds | Default 1800 |
| `gate` | `block`, `advise` | Overrides the level gate |
| `sarif` | boolean | The command writes SARIF to `{sarif}`. The baseline decides the result |
| `retries` | integer | Extra attempts for a check that is not deterministic. Default 0. A pass after a retry is recorded as flaky |
| `ok_exit_codes` | integers | Exit codes of a `sarif` command that mean it ran. Required when `sarif` is true |
| `cache` | boolean | Default false. At `task-close` and `phase-verify`, skip the check when its cache key is unchanged. Refused together with `sarif` |
| `inputs` | globs | Files hashed into the cache key. Empty hashes the whole tracked tree |
| `tools` | names | Executables whose `--version` joins the cache key, besides Python |

`[levels.<name>]` fields: `trigger`, `budget` in seconds, `checks`, and an
optional `gate` (default `block`). A `post-merge` or `schedule` level also
needs `area`, the subject of a `composer:area`. Other levels refuse `area`. Every check fails closed: a config error,
a missing plugin, a crashed runner, or a timeout never passes. A failed command
check records the last 4000 characters of its output in its check-run body.
Loading fails with an error that names `[checks]` and `[levels]` when
the retired stage, suite, or land-check sections are present.

`orchestra levels init` prints a starting catalog for the Python, Node, Rust,
and Go projects that git tracks, at the root and up to two directories below.
It proposes only tools that the repo configures; `Cargo.toml` and `go.mod`
count as configuring their standard commands. `--write` appends the proposal to
`orchestra.toml` after you approve it. The command writes nothing when
`[checks]` or `[levels]` exists, when it detects no check, or when the result
does not load. A Poetry project also gets a `poetry install` check. When no
Python unit runner can be chosen (no Python, several projects with none at the
root, or a nested Poetry lock), the `[verify.unit]` runner fails every
acceptance test until you replace it. Other stacks plug in through the
`orchestra.tuner.profiles` entry-point group.

`orchestra levels start` returns a `run_id`. Pass `--run-id` to poll,
collect, or cancel a specific run.

`orchestra levels run --level <name>` runs the checks of one level outside a
phase, with the gates and the budget of that level. It writes no records. A
store is optional. Without a readable store, no quarantine applies. A
`task-close` or `phase-verify` level needs `--base`. The output is the
`--trigger` output plus `level`. The command exits 1 when a blocking check does
not pass, or when any check awaits input. It exits 2 and runs no check for:

- an unknown level, or a level that lists no check;
- a missing `--base`, or a `--phase` flag;
- a plugin check in an approve-trigger level, because it needs phase records;
- a `{files}` command that gets no files. Only a check with a `scope` in a
  `commit`, `task-close`, or `phase-verify` level gets files.

Add `--bundle <out> --key <ssh key>` to write a signed result bundle. The bundle
is a JSON list of check-run payloads, each signed in the `tuner-check`
namespace. The revision must be HEAD and the worktree must be clean, before and
after the run. A signing failure writes no bundle.

`orchestra verify ingest` writes check-runs from signed bundles. Give one of:

- `--bundle <file>`: ingest one bundle file.
- `--commit <full sha>`: use `gh` to find the finished runs of the
  `[ci.workflows]` files for the commit. Download each `tuner-bundle*` artifact
  into a temporary directory. Read only the regular `.json` files in it. Each
  result revision must equal the commit.

Each result needs a signature from a signer on the default branch. One refused
result writes no record from any bundle. The command exits 1 for a refused
bundle. It also exits 1 when there is no finished run or no artifact, when an
artifact is expired or holds no `.json` file, or when `gh` fails.

After the check-runs, `verify ingest` writes one `tuner:finding` for each failed
blocking check-run of a `post-merge` or `schedule` level. It reads the gate and the area from
`orchestra.toml` at the result revision. An unknown level or check blocks.

- A `post-merge` finding goes to the phase that landed the commit. A `success`
  or `pending` `conductor:landing` matches when the commit or a parent is its `head_sha`, or
  both have the same tree. Without such a match, GitHub names the pull requests
  of the commit.
- With no matching phase or more than one, the finding goes to the level area
  and has an empty effort.
- A `schedule` finding always goes to the level area.

The command exits 1 when it cannot write a finding, for example when the area
record does not exist or GitHub fails. The check-runs stay written. Fix the
cause and run the command again to write the missing findings.

For each failed blocking check, `verify ingest` opens a `score:repair` with
source `check:<check id>` and pins the failed check-run as its repro. The repair
carries the finding's effort or area. New failures of the same check add
evidence to its open repair. A failure after a fix opens a new repair with
`recurrence_of` set to the earlier repair. Repeat ingest skips recorded
evidence and completes writes that failed on earlier attempts.

When a `post-merge` failure belongs to a phase, `verify ingest` also writes a
`tuner:escape` if every earlier level passed. It reads the check-runs of the
phase at the triggers `task-close`, `phase-verify` and `land`. It counts the
blocking checks whose `scope` overlaps the failing check; an empty scope overlaps
all. The latest result of each such check at each level must be `pass` or `skip`,
with at least one `pass`. A missing, failed or blocked result means no escape.
The escape lists the passing levels in `earlier_levels`. `schedule` failures and
failures with no phase write none. A repeat ingest writes none.

`orchestra levels tune` proposes level changes as `composer:idea` records. It takes
`--cwd` and `--store`. It never edits `orchestra.toml` or any other catalog file. It
reads the stored check-runs, skipping skipped and reused runs, and the `tuner:escape`
records. Each idea has no kind, label `tooling` and source `tune:<check id>`. Its reason is under `## Problem`.
A check in the catalog gets at most one proposal:

- `fix-flake`: at least 2 flaky revisions in the last 50 runs. A revision is flaky when
  it has both a pass and a fail, or a pass after a retry. `levels stats` uses the same rule.
- `later`: median runtime over 300 s, at least 20 runs, and no failure in its last 20 runs.
- `earlier`: median runtime under 60 s over at least 5 timed runs, and the check appears in an escape.

There is one open idea per check. A rerun changes only `## Problem` and keeps each other section and each pin. After you promote or
dismiss the idea, the next proposal opens a new one. With too little data the
command proposes nothing. The output lists each proposal with its check, action and idea.

`orchestra levels stats` prints JSON statistics for each check id in the stored
check-runs. It writes no records. It takes `--cwd` and `--store`. It exits
non-zero when it cannot read the store.

| Field | Meaning |
|---|---|
| `runs` | Check-runs that are not a skip and not reused. All other fields use only these |
| `median_s`, `total_s` | Runtime in seconds |
| `fail_rate` | `fail` results divided by `runs` |
| `flake_rate` | Flaky runs divided by `runs`. A run is flaky when it passed after a retry, or when the check has both a pass and a fail at its revision |
| `blocking_failures` | `fail` results of a check that the current catalog blocks on for the trigger of the run. Past quarantines do not count |
| `caught` | Blocking failures with a fix. A commit between the failing revision and the next pass of the same subject touches the check scope |
| `catch_rate` | `caught` divided by `blocking_failures` |
| `unresolved` | Blocking failures with a next pass, where git cannot resolve one of the two revisions. They are not caught |

A rate or runtime with no data is `null`. A pass that does not descend from the
failing revision, or that has the same revision, catches nothing.

A quarantine runs one check as advisory through a UTC date. A human creates it:

```bash
orchestra levels quarantine --check <id> --reason "<why>" --expires YYYY-MM-DD --approver <name> --key <path>
```

Set up the approver once:

1. Create a key that agents cannot use. Give it a passphrase. Do not add it to an ssh-agent.
   Run `ssh-keygen -t ed25519 -f ~/.ssh/tuner_quarantine`.
2. Add this line to `.tuner/allowed_signers`. Use the `--approver` value as the principal.
   `<name> namespaces="tuner-quarantine" ssh-ed25519 <public key>`
3. Merge the line to the default branch.

The command needs an interactive terminal and asks you to type the check id.
It then signs the record with `--key`. `ssh-keygen` asks for the passphrase on the terminal.
It writes a `tuner:quarantine` record with `signed_by` set to the approver and a `signature`.
It refuses when the trusted file has no line for the approver, or when signing fails.
It also refuses when the new signature does not verify, for example with a wrong `--key`.
A refusal writes nothing.
A new quarantine for the same check supersedes the earlier one.
Only an active, well-formed record whose `signed_by` equals its `approver` takes effect.
Its signature must verify for the approver against a line that names both the approver
and the `tuner-quarantine` namespace. A wildcard does not count.
Orchestra reads the trusted file as committed on the first of these refs that exists:
`refs/remotes/origin/HEAD`, `refs/remotes/origin/main`, `refs/heads/main`.
Level runs, `levels collect`, approve reviews, task close, land, and the phase gate apply it.
The phase gate reads the file only from the repository of the store project root.
No store record selects that repository.
The gate applies no quarantine when the phase Landing `Repo:` line names another repository.
A linked worktree of the store repository is the same repository.
A run that cannot read the store or verify a signature applies no quarantine.
A run warns about each active record it ignores and names the field. An expired record gives no warning.
`.tuner/allowed_signers` is part of the trust surface (`[verification.trust_surface]`).

Limits of the signature:

- Local git refs are not authenticated. A process with git write access can move them.
- The signature does not name a repository, a record, or a signing time.
  A revoked quarantine can be recreated until it expires.
- The signature covers the check id, not the check command.
- A process that can use the key or its passphrase can sign a quarantine.
- A process that controls `PATH`, the git environment, or the Orchestra code can fake the result.
- Review every change to `.tuner/allowed_signers` before you merge it.

After the expiry date the check has its own gate again.
A quarantine does not change `orchestra levels run --check <id>`, which exits by status.
It also does not change the output of the edit hook.

A `sarif` check fails on a finding that
`.tuner/baselines/<check>.json` does not hold. A pass lists baseline entries
that no longer occur. `orchestra levels run --check <id>` runs one check on
the whole tree, writes no records, and exits 1 on any result but pass. A command
check takes no `--revision`, `--base`, `--phase`, or `--store`. A plugin check takes
them with `--phase`. Run it
in CI as `uv run orchestra levels run --check <id>`. `orchestra levels
baseline <check>` rewrites the baseline from the latest such full run. It
refuses when the tree changed after that run. `.tuner/baselines/<check>.json` is part of the trust surface (`[verification.trust_surface]`).

Use temporary stores for tests. To exercise a Tuner technique against this
checkout without recording evidence, point `CANON_STORE` at an empty temporary
directory. [Skill contract tests](../tests/skills/test_skill_contract_consistency.py)
check documented Canon invocations against the registered schema modules.

## Repair proof

A phase that links a repair proves it at `phase-verify`. Delivery runs the regression test of
each open linked repair with the runner of `[verify.meta]`, or `[verify.unit]` when that is
not set. The runner must be a pytest runner that takes `{tests}` once and writes a JUnit report to
`{report}`. The run does not use a catalog check, so a quarantined or missing check cannot
skip it. `orchestra repair prove --phase <phase>` runs the same proof by hand.

One check-run for each repair has the subject `<phase>:repair-<slug>`, the trigger
`phase-verify`, the method `check` and the field `repair`. Its body names the repair, the test ID,
the head, the base commit, both outcomes and both outputs. It passes only when the test fails in
its body on `base` and passes on the head. The `base` run uses the merge base of `base` and the head.
It holds the test files of the head and the product code of `base`. A test file is any file
that the phase adds or changes under the pytest `testpaths`, and any `conftest.py`.

The check-run fails with one distinct reason:

| Reason | Meaning |
| --- | --- |
| `passes-on-base` | The test passes on `base`, so it does not show the bug. |
| `fails-on-head` | The test fails on the head. |
| `not-collected` | The runner did not collect the test. |
| `skipped` | The test is skipped or marked as an expected failure. |
| `timeout` | A run exceeded its time limit. |
| `setup-error` | The run stopped on a setup, teardown or collection error. |
| `import-error` | An import failed in any place, including a lazy import in the test body. A missing name shows a missing feature, not the bug. |
| `ambiguous` | The test ID selects more than one case. A parametrized test must name its case. |

A bug that is itself an import error needs another proof method and a sign-off. Delivery runs a
proof again only when the head, the test ID or the base commit changes.

The phase gate reads each proof through one term, `repair-proof:<slug>`. The term holds only
for a passing proof of the current test ID at the reviewed head. A repair with another proof
method (`repeat-run`, `visual`, `performance` or `other`) has no gate term. A person signs it off
at the published head with `orchestra repair sign-off`, and the merge waits for that sign-off.
The stage of every repair (needs you, needs a repro, ready to fix, being fixed or closed) comes
from `orchestra.conductor.phases.progress.repair_state`. A failed latest proof is reported
beside the stage.

## Meta-verifiers

Five `tuner.verify` plugins check the checks. Each one reads only `base..head`, so it
never reports debt that was already in the repo. `meta-trust-surface` and `meta-test-churn` run at `phase-verify`, and on the task diff at
task close. No level runs `meta-base-replay`, `meta-diff-coverage`, or `meta-sensitivity`.
They are slow and advisory, so run one by hand on a phase branch when you want its report:
`uv run orchestra levels run --check meta-sensitivity --phase <phase>`.

| Check | Question | Disposition |
|---|---|---|
| `meta-trust-surface` | Did the branch edit verification configs, CI workflows or baselines, or weaken lint or type rules? | `block` on unruled suppressions and policy weakenings. Trust-surface edits surface as `trust:*` obligations |
| `meta-test-churn` | Did the branch delete or skip tests, add tests with no assertion, or add mock-heavy tests? | `surface`. A deletion is exempt only when the file is gone at head and one plan sentence says that path is deleted, removed, or absent, or when one sentence says every `test_*.py` file in `tests/` root is moved and the same file name and test name exist under a destination that sentence names |
| `meta-base-replay` | Do the new and changed tests fail when run on `base`? | `advise` until its false positives are fixed |
| `meta-diff-coverage` | Did the tests run the lines and branches the branch added? | `advise` until its false positives are fixed |
| `meta-sensitivity` | Does a test notice when one hunk is reverted or a changed condition is flipped? | `advise` until its false positives are fixed |

An `advise` check reports its findings. It does not block or start a repair round.

`levels start --phase` reads the effort `kind` and the blueprint `domain` once and
passes them to the plugins. A plugin check run without `--phase`, or for a phase
with no effort or blueprint, fails with a reason. No default kind or domain exists.
A Python file counts as a test only when it sits under the pytest `testpaths` (`tests` when
unset). Vitest `*.test.ts` / `*.test.tsx` and Playwright `e2e/**/*.spec.ts` under
`dashboard/frontend` are recognized as tests, but `meta-test-churn`, `meta-base-replay`,
and `meta-diff-coverage` cannot audit that surface yet: a diff with no Python tests or
Python source to judge skips with `not supported for this surface` instead of
`no test diff` or `no tests found for the changed surface`. `meta-base-replay` judges
only tests whose lines the diff changed. A change outside every test function, such as
parametrize data, a fixture or a helper, widens the replay to the whole file, and so
does a deletion outside a test function. A `repair` whose changed test files judge no
test fails. The disposition follows this calibration:

| Meta-verifier | `deliver` (`general`) | `deliver` (`api-data`) | `deliver` (`guard-security`) | `repair` | `refactor` |
|---|---|---|---|---|---|
| `meta-trust-surface` | `surface` (unruled: `block`) | `surface` (unruled: `block`) | `surface` (unruled: `block`) | `surface` (unruled: `block`) | `surface` (unruled: `block`) |
| `meta-test-churn` | `surface` | `surface` | `surface` | `surface` | `surface` |
| `meta-base-replay` | `advise` | `advise` | `advise` | `advise` | `advise` (inverted) |
| `meta-sensitivity` | `advise` (hunk) | `advise` (hunk+mut) | `advise` (hunk+mut) | `advise` (hunk) | skip |
| `meta-diff-coverage` | `advise` | `advise` | `advise` | `advise` | `advise` |
| HEAD and CI integrity | `block` | `block` | `block` | `block` | `block` |

For `refactor`, `meta-base-replay` is inverted: characterization tests are
expected to pass at `base`, and a failure there surfaces a possible behavior change.
`meta-sensitivity` adds capped AST micro-mutation to hunk revert for `api-data` and
`guard-security`. It mutates changed lines only, and judges hunk and mutant cases on a
pool of at most 4 workers. Each worker has its own detached worktree and temporary home.
`[verify.meta-sensitivity] workers = 1` runs those cases one at a time. The caps stay
15 hunks, 20 mutants, and a 90s mutation budget.

HEAD and CI integrity needs no plugin. A `block` obligation counts only a
check-run recorded at the exact `HEAD` of a clean tree. A pass on a stale SHA or a
dirty tree leaves the obligation `not-run`. After landing, `orchestra merge-evidence`
reads CI for the exact PR head SHA. See [Merge evidence](#merge-evidence).

Every plugin returns `skip` with a reason when the diff has nothing in its scope,
and `error` when it fails to run, including a timeout or an unresolvable `base` or
`head`. A plugin failure on a `surface` check is surfaced and
never blocks. `meta-diff-coverage` runs the tests of each unpackaged directory
with its own `conftest.py` in a separate process. The check-run body is JSON: `plugin`, `kind`, `domain`, `base`, `head`,
`summary`, and the finding lists. The Proof Packet and the Reviewer brief show the
`summary` and each non-empty list with its count, capped at 10 lines. The
rest stays in the check-run body.

After a failed review, the next brief keeps Locked Contract, Pinned Artifacts,
Standing Constraints, Architecture Context, and the trust-surface section. It
replaces `## Phase diff` with the repair diff (`## Repair diff`) and the earlier
findings (`## Prior review`), and names `git diff <base>..<phase-head>` for the
full phase range. The brief lists each earlier blocking finding with its task, kind,
requirement, observed text and locations, and the callers of the Python modules the
repair changed (`## Affected callers`). No repair widens the brief back to the full
phase diff. On that review, a new blocking finding blocks only when it restates an
earlier finding (same task, kind and requirement), or names a location on a line the
repair diff added or changed, or in an affected caller. Any other new finding is
recorded non-blocking with a `follow_up:` subject and an open `composer:idea` that has no kind. The idea has the source `review:<phase>`, a title from the first line of what was observed, `## Problem` for what was observed and `## Success` for what is expected.
Recorded review bodies are canonical; a body with a blocking finding that lacks its
basis or locations is rejected.

## Merge evidence

Set `[merge_evidence]` and `adapter = "github-actions"` in `orchestra.toml` to
read CI evidence independently from the landing adapter. After
`orchestra land --phase <phase>` publishes the pull request, run
`orchestra merge-evidence --phase <phase>`. Run it again after checks finish,
after a rerun, or after the pull request head changes.

The GitHub landing adapter waits for CI if you omit `[merge_evidence]`.
With `[merge_evidence]` set, use `merge-evidence` to check CI after publication.
The GitHub Actions evidence adapter requires configured checks on the PR head.
It reads check-runs and statuses for the exact PR head SHA. A result that covers
another SHA never counts: the recommendation stays unresolved.
Required results on GitHub's test merge commit leave the recommendation unresolved.

The command records the observation in Canon and prints the recommendation,
phase verification result, required checks, and run links. Exit status 0
means the evidence is ready for human merge approval. Exit status 1 means
the evidence is blocked or unresolved. Exit status 2 means the command failed.

## Signing key for post-merge and scheduled levels

The `post-merge` and `scheduled` workflows run `orchestra levels run --level <name>`
for each of their levels and upload the signed bundle as the artifact `tuner-bundle-<name>`. They sign with
the repository secret `TUNER_SIGNING_KEY`. Without the secret, the level runs and the
job fails with an error that names the secret. A pull request never runs these workflows.

A human sets up the key once:

```bash
ssh-keygen -t ed25519 -N "" -C orchestra-ci -f ./orchestra-ci-key
gh secret set TUNER_SIGNING_KEY < ./orchestra-ci-key
printf 'orchestra-ci namespaces="tuner-check" %s\n' "$(cut -d' ' -f1,2 ./orchestra-ci-key.pub)" \
  >> .tuner/allowed_signers
rm ./orchestra-ci-key ./orchestra-ci-key.pub
```

Merge the `.tuner/allowed_signers` change to the default branch. Ingest trusts only
the signers on that branch. Then run `orchestra verify ingest --commit <sha>` to
read the bundles of a merged commit. `.tuner/allowed_signers` is part of the
trust surface and edits to it are surfaced in Proof Packets and Reviewer briefs.

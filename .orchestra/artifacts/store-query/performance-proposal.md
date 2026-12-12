> Planning note: where this proposal and the phase blueprint differ, the blueprint contract wins. Align replaced the in-memory-first step with SQL in the same phase, and deferred P3 (saved answers) until after `store-query` is measured.

# Performance — 100x proposal for the CLI and the dashboard

All numbers come from this machine (24 cores, WSL2, Python 3.13.3) on 2026-12-11, against the live
store: 34,606 records, 76 MB of record JSON, 271 phases, 1,691 work items, 18,372 check runs.

## 1. Result in one table

| Command / path | Today | Target | Floor (see §6) | Speedup at target |
|---|---|---|---|---|
| `orchestra status` | 32.0 s | 0.05 s | 0.03 s | 640x |
| `orchestra handoff` | 42.5 s | 0.10 s | 0.03 s + render | 425x |
| `canon list --type score:phase` | 2.5 s | 0.05 s | 0.03 s | 50x |
| `canon validate` (full) | 21.5 s | 4 s | ~1.5 s | 5x |
| `hook-stop` (every agent stop) | ~22 s | 0.05 s | 0.03 s | 440x |
| `hook-start` (every session start) | ~60 s | 0.10 s | 0.03 s + render | 600x |
| `orchestra --help`, any arg error | 0.45 s | 0.04 s | 0.02 s | 11x |
| Dashboard `/api/snapshot`, `/api/hub` after any write | ~30 s | 0.05 s | 0.03 s | 600x |
| Dashboard `/api/token` poll | 0.15 s | 0.001 s | <0.001 s | 150x |
| `deliver run` (one phase) | hours | ~0.5x of today | agent critical path + one test run | **2x, not 100x** — proof in §6.3 |

Read commands and the dashboard can go 100x or more. `deliver`, `land` and `verify` cannot.
Agent jobs and the test suite set their time, and orchestra does not own that time.
Section 6.3 proves the bound from stored data.

## 2. Where the time goes (measured)

### 2.1 `orchestra status` (cProfile, 32 s wall)

| Cost | Cause |
|---|---|
| 73.7 s cum (profiled) | `read_work_item` runs **2,040,548 times** for 1,691 work items: ~1,200 parses of each record. |
| 51 s cum | `views/read/task.py:371 belongs` runs once per (check × task). Each call scans **every** work item. This is O(checks × tasks × work_items). |
| 20 s cum | `conductor/phases/workflow/signoff.py:14 _belongs` is a copy of the same scan. |
| 16 s cum | `score/lookups.py:75 _same_ids` is the guard of the prepared-record cache. It compares all 34,606 ids on **every** lookup (24.7 M generator steps). The guard costs more than the cache saves. |
| 5 s | `landing.py:112 _landing_records` and `blueprint.py:141 current_blueprint_record` scan all records once per phase. |
| 2.2 s | `load_catalog`: read 34,606 rows, shape-check, derive. This runs once and is correct. |
| 0.8 s | 250 `git rev-parse` forks, one per phase ref (`stages.py:110 refs_fingerprint`). |
| 0.4 s | Import of every subcommand module before argument parsing (`orchestra/cli.py:8-18`). |

`status` prints 18 lines. Only 6 work items are `in_progress` and 9 are `planned`. The command
still computes full progress for all 271 phases, and 250 of them are done.

### 2.2 `orchestra handoff` (42.5 s)

`_same_ids` alone costs 22 s (48 M generator steps). `open_phase_progress` and `render_view`
fill the rest with the same scan-per-phase pattern as `status`.

### 2.3 `canon validate` (21.5 s)

| Cost | Cause |
|---|---|
| 12.5 s | `record_errors` per record. |
| 5.8 s | `copy.deepcopy`, 4.2 M calls, ~3 per record. |
| 3.0 s | `inspect.signature`, 103,850 calls: computed per record, never cached. |
| 6.5 s | `check_integrity`: recompute 147,542 revision hashes (needed for a full check). |

### 2.4 `canon list --type score:phase` (2.5 s)

`cmd_list` calls `Project.records()` and reads all 34,606 records to return 364. The index
`records_subject(record_type, subject)` exists. A direct indexed read of the same 364 rows takes
**6.4 ms**.

### 2.5 Dashboard

`dashboard/backend/server/service.py` caches by store change token. That is correct, but every
write changes the token. During a `deliver` run the store changes every few seconds. Each change
triggers a full `load_snapshot`: the same 30 s as `status`. `change_token`
(`sqlite_backend.py:609`) reads and hashes all 34,606 `(record_id, revision)` pairs on every poll:
150 ms.

### 2.6 Prototype: three patches, output byte-identical

A scratch script monkeypatched three functions. It did not change the repository.

1. `_same_ids`: return `True` when the caller passes the same list object (identity) that matched before.
2. `read_work_item`: memoize per record object.
3. `belongs` / `_belongs`: build one index of live work items per phase, once per list. Keep the
   original order.

| Command | Before | After | Output |
|---|---|---|---|
| `orchestra status` | 32.0 s | **10.9 s** | `cmp` identical |
| `orchestra handoff` | 42.5 s | **9.1 s** | `cmp` identical |

The remaining 10 s spreads over per-phase scans (§2.1 rows 4–6) and progress for 271 phases.
The same pattern also drives the 160,927 calls of `read_check_run` (9 parses per check).

## 3. Root cause

The read layer has one shape: every function takes the full record list and filters it.
`list_records(records, type)`, `_landing_records(records, phase)` and `belongs(check, task, work_items)`
all follow it. Callers call these functions in loops over phases, tasks and checks. Each loop
level multiplies the cost by N. Nothing keeps an index, so each join is a nested scan.

The second cause: each process rebuilds everything from the full store, and so does each
dashboard token change. Done phases are immutable, but the code recomputes them on every read.

## 4. Proposal

Do the work in this order. Each step ships alone and keeps output identical. Each step has a
regression test that asserts `status`, `handoff` and the dashboard snapshot stay equal to the
output before the change, on a seeded store.

### P1 — Index once per catalog (target: `status` ≈ 2.5 s, `handoff` ≈ 3 s)

Add a `CatalogIndex` to `orchestra.views.read.store.Catalog`. Build it lazily, once per catalog:

- `by_type`, `by_id` (exists in part).
- `by_phase[record_type][phase]` for work items, acceptances, landings, blueprints and proof packets.
- `by_work_item[record_type][name]` for assignments, amendments and execution reports.
- `live_work_items_by_phase[phase]`, in catalog order.
- Subject-prefix maps for check-run ownership (`owning_work_item`).
- Typed-record caches: `WorkItem`, `Acceptance` and `CheckRun` parse once per record.

Then rewrite the hot callers against it:

- `views/read/task.py:371 belongs`, `signoff.py:14 _belongs`: candidates from `live_work_items_by_phase`.
- `views/read/task.py:260 _last_record_at`: stamps from `by_work_item`.
- `landing.py:112`, `blueprint.py:141`, `lookups.py live_work_items`: from `by_phase`.
- `snapshot.py:_phase_updated_at`: members from `by_phase`, not a scan of `tasks`.

Replace the `_same_ids` guard with an identity check on the list object. When identity
fails, keep the full id comparison. The guard still detects a wrong list, and the common path
costs O(1).

Expected cost: catalog load (2.2 s) + O(records) index build (~0.3 s) + O(output) work.

### P2 — Push filters into SQLite; make the change token O(1) (target: `canon list` 0.05 s, token 1 ms)

- `canon list --type T [--state S]`: query `WHERE record_type = ? [AND lifecycle_state = ?]`
  on the existing indexes. Compute `derived` for the result set only. `ready` and `wave` need
  their dependency records. Fetch those by id.
- `canon get --id`: one primary-key read. It already reads one row; check that no full read
  follows it.
- `change_token`: add `meta.change_seq`. Every accepted write increments it in the same
  transaction. Canon is the only writer (AGENTS.md, Canon), so the counter is exact. The token
  becomes one primary-key read.

### P3 — Materialized read model (target: `status` 0.05 s, dashboard 0.05 s)

P1 still reads the full store once per process. To reach the floor, keep the snapshot inputs in
the store and update them incrementally:

- Add `projection` tables in the canon SQLite file, keyed by `(view, key)`: per-phase progress,
  per-effort counts, needs-you items. Each table stores the `change_seq` and the git-refs
  fingerprint that produced it.
- On read, recompute only the phases whose records changed after the stored `change_seq`. The
  `ops` table already gives the changed record ids. Map each changed record to its phase with
  `record_phase`. Recompute the effort row of each touched phase. Done phases with an unchanged
  ref fingerprint never recompute.
- Read all git refs with one `git for-each-ref` (measured 9 ms for 537 refs), not 250
  `rev-parse` forks (0.8 s).
- The dashboard uses the same projection. A write during `deliver` touches one phase, so the
  snapshot refresh costs one phase of work, not 271.

The projection is a cache, not a source of truth. Add `canon validate --projection`: recompute
every row from scratch and compare. Run it at phase-verify. A mismatch is a failure, not a
fallback.

### P4 — Lazy CLI import (target: `--help` 0.04 s, every command −0.4 s)

`orchestra/cli.py` imports ten command packages before parsing. Keep a static table of
`(name, help, module path)`. Import only the selected module after `parse_known_args`. Build the
subparser of a command only when the command runs or its `--help` prints. Add a test that
`python -X importtime -m orchestra.cli status --count` imports no `orchestra.conductor.landing`
module.

### P5 — Incremental validation for the hooks (target: `hook-stop` 0.05 s)

`hook-stop` runs a full `project.validate()` (21.5 s) to find errors that are new in this session.
`hook-start` also runs one to save a baseline (`stage/hooks.py:89-94`).

- Save the baseline as the `change_seq` and the error set at session start.
- At stop, validate only the records written after that `change_seq`, plus the records that
  reference them (`referenced_by` is already derived). Report errors in that set that are not in
  the baseline.
- Keep full `canon validate` for CI and phase-verify. Then fix its constants: cache
  `inspect.signature` per rule function, and drop the per-record `deepcopy` where rules do not
  mutate (freeze the record or test that each rule leaves it unchanged). Expected: 21.5 s → ~4 s.

### P6 — Dashboard push (no polling cost)

With P2, `/api/token` costs one row read. Add one SSE endpoint: it emits when `change_seq` or the
ref fingerprint changes. The frontend refetches only the views whose projection keys changed.

### P7 — Orchestration: remove repeated external work (target: ~2x on `deliver`)

These steps do not reach 100x. §6.3 shows why. They remove the waste that the data shows:

1. **Reuse check results across triggers.** 222 `land` check runs repeated a check that already
   ran at `phase-verify` on the same revision: **24,338 s (6.8 h)**. Across all triggers,
   1,522 runs repeated a `(revision, criterion)` pair: **45,108 s (12.5 h)**. `check.py:385`
   already reuses within one trigger. Extend the reuse key to `(revision, command, environment
   hash)` across triggers. Exempt checks that must re-run by design, such as flake detection.
2. **Test impact selection before land.** `test-orchestra` runs 7,551 tests in a median 276 s on
   24 workers. At task-close and phase-verify, run the tests that import the changed modules
   (from the import graph that `lint-imports` already builds). Run the full suite once, at land.
3. **Measure the dispatch gap.** Execution reports show a median 893 s per task, but the agent
   job takes 428 s. A median of **173 s per task** (37% of task time) sits outside the job:
   dispatch to job start, and job end to evidence receipt. No record splits this gap. Add
   `queued_s`, `setup_s` and `checks_s` to the execution report before any optimization.

## 5. Order and size

| Step | Size | Gain alone | Risk |
|---|---|---|---|
| P1 index | M | status 32 → ~2.5 s | Low: pure functions, byte-equal tests |
| P4 lazy import | S | −0.4 s on every call | Low |
| P2 SQL pushdown + token | S | list 2.5 → 0.05 s, token 150 → 1 ms | Low |
| P5 incremental hooks | M | stop 22 s → ~0.05 s | Medium: baseline semantics |
| P3 projection | L | status/dashboard → ~0.05 s | Medium: needs the `--projection` audit |
| P6 SSE | S | dashboard idle cost → 0 | Low |
| P7 orchestration | M | deliver ~2x | Medium: reuse key correctness |

P1 alone gives 13x on `status` and removes the dashboard stall. Do it first.

## 6. Floors and proofs

### 6.1 Read commands: floor ≈ 30 ms in Python

Any CLI read must do three things: start a process, open the store, and read the bytes that
decide the answer. Measured costs:

| Step | Measured |
|---|---|
| `python -S -c pass` (interpreter start) | 15–18 ms |
| Start + open SQLite + one grouped indexed query on work items | 29–35 ms |
| One indexed read of the 364 phase rows | 6.4 ms |
| `git for-each-ref` (537 refs) | 9 ms |

With P3, the bytes that decide `status` are the projection rows: O(efforts), 18 rows. The output
cannot exist before those bytes are read, so no design reads less. The floor is interpreter
start + store open + O(output) read ≈ 30 ms. The P3 target of 50 ms is within 2x of that floor.
The extra 20 ms is the import of the canon package (`import orchestra.canon.workspace` = 55 ms
today) and the ref read.

Below 30 ms, the process must not be Python. A compiled client, or a request to a resident
daemon over a socket, costs about 1–3 ms. That is the physical floor: one `exec` plus one read
from the page cache. This proposal does not recommend it. At 30–50 ms, a human cannot notice
the difference, and a second implementation of the store reader costs more than it saves.

### 6.2 Full `canon validate`: floor ≈ 1.5 s

A full validation must read and parse every record and recompute every revision hash. A direct
read of all rows takes 0.18 s. A `json.loads` of all of them takes 0.77 s. The 147,542 hash
recomputes take about 0.5 s of the 6.5 s integrity check. The floor is about 1.5 s, so 100x on a
full validate is not possible: 21.5 s / 100 = 0.2 s, and the parse alone takes 0.77 s. The hooks
do not need a full validate (P5), so this floor does not limit them.

### 6.3 `deliver`: 100x is impossible — proof

Let *T* be the wall time of one task and *J* the agent job time inside it. Orchestra cannot make
the model answer faster. Even if all non-job time took zero seconds, the task-level speedup is at
most *T / J* (Amdahl's law with the serial part = *J*).

From the stored execution reports with both fields (n = 20): median *T* = 893 s,
median *J* = 428 s. So the maximum task speedup is **893 / 428 ≈ 2.1x**, not 100x.

The phase level has the same bound. A phase needs at least one regression run before it lands.
Today that is a median of 276 s for `test-orchestra`, and test impact selection does not apply to
the gate run. The phase floor is:

> critical path of the agent jobs across waves + one full required check run + the review job.

P7 removes the duplicate runs and the unmeasured dispatch gap. It approaches that floor, at
about 2x. To go further, the job count or the test-suite time itself must change. That is a
product and test-design decision, not a CLI speed fix.

## 7. Caveats

- The deliver proof uses 20 execution reports that carry both duration fields. Older reports do
  not. Re-check the ratio once P7 step 3 adds the split timings.
- Some repeated check runs may be intentional, for example reruns after a flaky fail. Audit the
  45,108 s figure before you set the reuse key.
- All timings are from WSL2. Native Linux fork and file I/O are faster. The ratios hold.
- The prototype is not production code. It monkeypatched module globals in one process. P1 must
  move the same logic into `Catalog` and remove the per-call scans in the callers.

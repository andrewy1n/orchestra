# Profile of full `canon validate`

Measured 2026-12-12 on this machine (24 cores, WSL2, CPython 3.13.3). No production code was changed.

`Project.validate` is the function `cmd_validate` calls. It was timed in-process. The `canon` CLI was not run. Cumulative seconds below nest: `record_errors` includes `rule_errors`, which includes `deepcopy` and `inspect.signature`. Self seconds do not nest. Profiled seconds include cProfile overhead (live profiled wall 17.642 s against an unprofiled 8.362 s).

## How the stores were opened

The live database at `~/.canon/orchestra/canon.db` was copied with SQLite's backup API from a read-only connection into a temp directory, with a copy of this worktree's `.canon` config and schemas and a local store binding. Validate opened that copy read-only. The live store was not validated.

The real-shape fixture came from `scripts.benchmark_cli.build_fixture(..., real_shape=True)` in a temp directory. `ORCHESTRA_JOB` was unset only while that temp store was built.

## Wall time

| Store | Records | Ops | Revisions | `Project.validate` | Error list | Extra `records()` count |
|---|---:|---:|---:|---:|---:|---:|
| Live-store copy | 34,998 | 41,692 | 44,189 | 8.362 s | 0 errors | 0.889 s |
| Real-shape fixture | 34,308 | 34,308 | 34,308 | 5.794 s | 0 errors | 0.527 s |

The extra count is `cmd_validate` calling `project.records()` after a clean validate so the JSON can include `records`. It is outside `Project.validate` and outside the error list. In-process command time on the live copy is 9.251 s. Process start is not in these numbers. Both are under the 12 s ceiling.

The profiled run returned the same empty error list as the unprofiled run.

## Live copy: ranked self time

cProfile of `Project.validate`. Ranked by self seconds. 17.638 s of self time across the whole profile.

| Rank | Cost | Self s | Calls | Drop without changing the error list |
|---:|---|---:|---:|---|
| 1 | `copy.deepcopy` | 2.565 | 105,024 | Yes. One copy of the input per rule per record (3 × 34,998) plus 30 copies of records `resolve_subject` returned. |
| 2 | `sqlite3.Connection.execute` | 1.273 | 89,756 | The checks stay. 31,966 of the calls are `record_exists` for archived history snapshots. An id set saved before `check_integrity` pops matched records answers the same check. |
| 3 | `dict.get` | 1.236 | 11,469,298 | No. Spread through the checks that stay. |
| 4 | `json.decoder.raw_decode` | 1.134 | 178,662 | No. Parsing records, ops, and revisions. |
| 5 | `json.encoder.iterencode` | 0.986 | 184,181 | No. Canonical JSON for `compute_revision`. |
| 6 | `copy._deepcopy_dict` | 0.835 | 105,024 | Yes. Inside the `deepcopy` above. |
| 7 | `inspect._signature_from_function` | 0.585 | 104,994 | Yes. Once per rule per record. Three rule callables. |
| 8 | `payload_errors` | 0.565 | 34,998 | No. Field checks. |
| 9 | `rule_errors` (the loop itself) | 0.502 | 34,998 | No. The rule calls stay. The droppable work is the copy and the signature. |
| 10 | `check_integrity` (the function itself) | 0.487 | 1 | No. Full validate keeps this check. |
| 11 | `builtins.id` | 0.394 | 5,404,444 | Yes for the share inside `deepcopy`'s memo. |
| 12 | `Cursor.fetchall` | 0.379 | 5 | No. The full-table reads. |
| 13 | `inspect._signature_from_callable` | 0.349 | 104,994 | Yes. Inside the signature cost. |
| 14 | `inspect.Parameter.__init__` | 0.312 | 314,982 | Yes. Inside the signature cost. |
| 15 | `builtins.isinstance` | 0.297 | 3,126,507 | No. |
| 16 | `re.Pattern.match` | 0.239 | 680,809 | No. Subject and section checks. |
| 17 | `value_errors` | 0.207 | 325,590 | No. |
| 18 | `_append_record_ref_errors` | 0.207 | 1 | No. `record_refs` must match the payload. |
| 19 | `copy._deepcopy_atomic` | 0.205 | 3,844,564 | Yes. Inside `deepcopy`. |
| 20 | `json.loads` | 0.196 | 178,662 | No. Cumulative 1.646 s. |

`execute` callers, same profile, time in `execute`: `check_integrity` 0.760 s (3 calls, the full scans including `PRAGMA integrity_check`), `record_exists` 0.199 s (31,966 calls), `_chain` 0.180 s (34,998 calls), `history_exists` 0.134 s (22,778 calls).

## Live copy: phases by cumulative time

These rows contain the rows above. Do not add them to the self-time table.

| Phase | Cumulative s | Calls | Drop without changing the error list |
|---|---:|---:|---|
| `record_errors` | 10.606 | 34,998 | No. |
| `rule_errors` | 8.305 | 34,998 | No. Contains the next two rows. |
| `copy.deepcopy` | 5.170 | 105,024 | Yes. |
| `check_integrity` | 5.102 | 1 | No. PRAGMA, op-chain fold, `record_refs`, and history hashes stay in full validate. |
| `inspect.signature` | 2.428 | 104,994 | Yes. Cache per rule. |
| `payload_errors` | 1.712 | 34,998 | No. |
| `json.loads` | 1.646 | 178,662 | No. |
| `compute_revision` | 1.546 | 114,185 | The check stays. 34,998 calls re-hash a record JSON `_checked_record` already hashed. The other 34,998 are that first hash. The remaining 44,189 hash history snapshots. |
| `json.dumps` | 1.354 | 184,181 | No. |
| `iter_chains` | 0.973 | 34,999 | No. One `_chain` query per record id (0.935 s, 34,998 calls). |
| `validate_append_only_history` | 0.555 | 1 | No. |
| `history_exists` | 0.511 | 22,778 | No. |
| `value_errors` | 0.523 | 325,590 | No. |
| `_append_record_ref_errors` | 0.350 | 1 | No. |
| `section_errors` | 0.149 | 34,998 | No. |
| `composer_rules` | 0.032 | 34,998 | No. |
| `tuner_rules` | 0.004 | 34,998 | No. On validate, `for_write` is false and the body returns immediately. |
| `conductor_rules` | 0.004 | 34,998 | No. Same. |
| `RecordIndex.of_type` | 0.000 | 6 | No gain. `referrers` ran 6 times and `resolve_subject` ran 30 times. |

`compute_revision`'s 114,185 calls are 34,998 + 34,998 + 44,189. Reusing the first digest for the second comparison keeps both tamper messages (`revision tamper detected` from `_checked_record`, and `materialized record differs from stored content` from `check_integrity`).

`check_integrity` calls `record_exists` once per archived revision after it has popped matched ids out of its record dict. A set of ids saved before that pop answers the same orphan-snapshot check.

The three built-in rules (`composer.rules`, `conductor.rules`, `tuner.rules`) only read the record and the records `resolve_subject` and `referrers` return. They do not write those objects. Skipping `deepcopy` for those plugins leaves the same messages.

## Wall check of the two drops

Same live-store copy, still in-process, wrappers only. Each run returned 0 errors.

| Run | Seconds |
|---|---:|
| Warm baseline | 8.134 |
| `inspect.signature` cached per callable | 6.971 |
| `deepcopy` returns its argument | 6.711 |
| Both | 5.703 |
| Warm baseline again | 7.743 |

The first unprofiled run, in a fresh process, was 8.362 s. Against the two warm baselines, both wrappers together save about 2.0 s to 2.4 s. The page cache was warming across the series, so the pair of baselines is the comparison. After those two drops the warm time is 5.703 s. The next self-time costs are `execute`, JSON parse/encode, `payload_errors`, and `check_integrity`, and those checks stay. The duplicate revision hash and the `record_exists` queries are the only further drops that keep the same error list, and each is a fraction of a second in this profile.

`of_type` is not one of those costs on a full validate of this store.

## Real-shape fixture

Unprofiled `Project.validate` 5.794 s, 0 errors, 34,308 records. Profiled wall 14.077 s. Same three rules, so signature calls are 3 × 34,308 = 102,924. `deepcopy` calls are 102,924: one input copy per rule per record, and no resolved-subject copies. `compute_revision` calls are 102,924 = 3 × 34,308 (first read, integrity re-hash, one revision row per record).

| Phase | Cumulative s | Calls | Drop without changing the error list |
|---|---:|---:|---|
| `record_errors` | 9.000 | 34,308 | No. |
| `rule_errors` | 7.206 | 34,308 | No. Contains the next two. |
| `copy.deepcopy` | 4.120 | 102,924 | Yes. |
| `check_integrity` | 3.502 | 1 | No. |
| `inspect.signature` | 2.399 | 102,924 | Yes. |
| `payload_errors` | 1.324 | 34,308 | No. |
| `json.loads` | 1.051 | 165,915 | No. |
| `compute_revision` | 1.009 | 102,924 | Same split as the live copy: one third of the calls repeat the first-read hash. |
| `json.dumps` | 0.895 | 171,540 | No. |
| `Connection.execute` (self) | 0.944 | 91,676 | Same role as on the live copy. |
| `validate_append_only_history` | 0.624 | 1 | No. |
| `history_exists` | 0.572 | 28,677 | No. |
| `_chain` | 0.502 | 34,308 | No. |
| `value_errors` | 0.336 | 246,398 | No. |
| `_append_record_ref_errors` | 0.249 | 1 | No. |
| `composer_rules` | 0.029 | 34,308 | No. |

The fixture is one create per record, so integrity has less history to fold than the live copy (3.502 s cumulative against 5.102 s). The ranking is the same: `deepcopy`, then `check_integrity`, then `inspect.signature`.

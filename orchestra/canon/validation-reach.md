# Validation reach

Full validation uses a single store snapshot. Incremental validation needs the
same inputs for each error it can replace. Keep the records whose errors are
recomputed distinct from lookup inputs used to validate those records. For
example, a referrer's other references must still resolve, even when their
targets have no errors to recompute.

| Check | Record reads | Reach |
| --- | --- | --- |
| Envelope and sections | All top-level key names. Required keys are `id`, `record_type`, `subject`, `lifecycle_state`, `payload`, `relationships`, `recorded_at`, `revision`. Optional keys are `body`, `time`, `provenance`. Type, subject, state and section contents are validated against the schema. | Owning row. |
| Payload | Every key and value in `payload`, including nested list members. The installed schema determines required/optional fields, value forms, enums, retired values, and allowable target types. | Owning row plus targets for every schema `ref` form, including list elements and union targets. Subject references use existence of any sibling. Pinned references use literal record ID and target type. |
| Relationship shape and targets | `id`, `record_type`, all `relationships` keys and values. Allowed keys are `supersedes` and `corrects`, depending on lifecycle. Target existence is by ID. | Owning row and relationship targets, with reverse lookup when a target changes or disappears. |
| Subject resolver and rule referrers | `id`, `record_type`, `subject`, `lifecycle_state`, `recorded_at`, `relationships.corrects`, and the requested payload field. | All siblings for the resolved key and incoming correctors for candidate IDs. Resolution prefers uncorrected, unsuperseded rows, falls back to all siblings, and orders by timestamp then ID. Referrers match scalar fields and list entries, and exclude corrected and superseded rows. |
| Composer | `record_type`, `lifecycle_state`, `subject`, `body` for the idea sections, `payload.status`, `replaced_by`, `area`, `kind`, `labels`, `dismissed_reason`, `effort`, `phase`, `milestone`, `artifact_pins`. Retired-area checks read the resolved area's status and replacement. Area retirement also reads the types and subjects of placements, product items and open ideas that use the area, including idea status. Area replacements resolve another area's status. | Owner plus outgoing area and replacement targets and incoming area/replacement users. Recompute both ends when a source moves away, since the old area can lose a use. |
| Conductor | `record_type`, `body` for proof packets and repair sections. Repairs read `title`, `source`, `effort`, `area`, `regression_test`, `exception`, `exception_approved_by`, `resolution`, `resolution_reason`, `duplicate_of`, `recurrence_of`, `repro`, and the pinned run’s `result`. Phase links read `repairs`, `id`, `subject`, `lifecycle_state`, and `relationships.supersedes`. | Owner, linked repairs, phases referring to those repairs, and pinned repro runs. |
| Tuner | `record_type`, `payload.criterion_id`, `payload.phase` for requirement check-runs. | Owner. Write-only. |
| Current lifecycle | `record_type`, `subject`, `lifecycle_state`, `id`. | Complete old and new same-type subject groups. Preserve full validation's ordering of IDs in the group error. |
| Supersession | `relationships.supersedes`, `id`, `record_type`, `subject`, `lifecycle_state` of source and target. Counts all successors per superseded ID. | Old and new targets and all incoming successors for IDs whose count or target checks are recomputed. |
| Correction | `relationships.corrects`, `id`, `record_type` of source and target. Counts all correctors per existing target. | Old and new targets and all incoming correctors for affected IDs. Include subject and referrer dependencies when correction changes their visibility. |
| Append-only audit | `record_type`, `id`, `revision` and the matching revision row's archive flag and recorded type. | Lookup the live owner's archived revision by its composite key. |
| Materialized integrity | Raw record JSON, every semantic envelope field for the revision hash, and the nine materialized columns `record_id`, `record_type`, `subject`, `lifecycle_state`, `revision`, `recorded_at`, `payload_json`, `body`, `relationships_json`. Op-chain fold reads accepted operation outcomes and full record states in sequence order. Ref integrity reads `effort`, `milestone`, `phase`, `work_item`, `assignment`, `acceptance`, `depends_on` and stored ref rows. | Queries keyed by physical record ID against records, ops and refs, including deleted IDs. Key by the physical ID even when the envelope is malformed. |
| Store-wide integrity | SQLite page integrity and every revision row's owner ID, revision, JSON/hash, archive flag and live owner's type. The full ref check also finds orphan index rows. | Full validation runs the page check and store-wide tamper scan. Out-of-band changes to ops, revisions or refs can bypass the record change token, so the token cannot identify arbitrary newly introduced corruption elsewhere in the store. |

## Lookup choices

- Use `record_changes` for changed and deleted IDs, `records_subject` for
  exact (type, subject) lookups and siblings, and the record primary key for
  pinned and relationship targets.
- Use `record_refs` for reverse lookups. It indexes every reference field that
  a schema declares, as listed in `INDEXED_REFERENCE_FIELDS`, and every text
  value in `relationships_json` under the field `relationships`. A guard test
  fails when a schema adds a reference field that the index lacks. A lookup
  for an unindexed field still works, as a scan of the declaring types.
- An empty literal area value is not indexed, so its lookup scans the declaring
  types. Composer's reverse area lookup uses placement, product item and idea.
- For incoming `supersedes` and `corrects`, look up the target IDs under the
  field `relationships`. A malformed cross-type edge can itself produce an
  error, so do not restrict to the target type.
- For deletions, read the latest accepted record before deletion by its ID
  in the op history. Use its prior subject and outgoing edges. Updated
  records also need their old keys and edges when an update removes a
  dependency. Accepted history for changed IDs is a conservative source
  when the baseline version is unavailable.
- Revision rows change without a record write, so they do not move the change
  token. The `history_counter` and `history_changes` table track them through
  triggers on `revisions`. The hook baseline stores the history mark next to the
  token. A baseline without a mark takes a full validation. Incremental
  validation adds every ID whose history changed to the recomputed set.
- The index schema is version 7. A store at an older version migrates when a
  writer opens it. Read-only opens of versions 4 and 6 scan fields added to
  the index later. Other older versions fail and name `canon validate` as the
  fix. A migration starts a new change epoch, so a
  saved session baseline falls back to a full validation once. The external
  rules caveat holds: with external rules installed, a changed token requires
  full validation.

The hook test compares the exact set of reported errors with
`Project.validate()` after subtracting the baseline. It includes changes
that normal write validation would reject, applied through the storage API
so the real operation history, materialization and change tracking are exercised.

The hook tests enforce a budget of 64 decoded record rows and 64 traced SQLite
statements for a single edited area through both the Project method and the
stop handler. To run the same cases with the real-shape fixture, use
`ORCHESTRA_BENCHMARK_HOOK_STOP=1 uv run pytest tests/test_hooks.py -k read_budget`.
Process wall time on a live-store copy is a separate measurement.

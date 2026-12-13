# Ensure the current project has an orchestra store

This plugin is installed once. Do **not** copy skills, rules, or this
repo into the work project. Store selection comes from the versioned
`.canon/store-binding.json`; `.canon/config.json` contains store mechanics.
Project verification and landing policy comes from the root `orchestra.toml`.
In this repository,
records live in the shared SQLite database outside the worktree. Planning
commands opened from any worktree use that same database.

Requires `canon` and `orchestra` on PATH. Call both by name. Never
resolve a checkout path or a plugin root to run them.

## Which store

Dashboard and `orchestra store` resolve one SQLite database for this
repository under `~/.canon/<repo-name>/`. The tracked
`.canon/store-binding.json` selects `{"store":"global"}`, so every
worktree uses the same records. `.canon/config.json` selects the SQLite
backend, and `.canon/schemas/` keeps the schema snapshots used for
validation.

Run `canon` from any worktree in this repository. Do not pass a checkout
path or a plugin path to select the database. Use `orchestra store path`
to inspect the resolved location.

Run `canon backup` to create a retained backup in the repository's
`~/.canon/<repo-name>/backups/` directory before maintenance. SessionStart checks
the newest backup and creates one when it is older than 24 hours.

Copying a backup file over `canon.db` restores that file's change epoch and
counter. A later write increments the counter only, so it can repeat a change
token a reader has already seen for that epoch. `canon import` and `canon merge`
write a new epoch. Copying a backup file back does not.

## Runtime commands

These are named commands, not files inside a checkout:

- `canon` writes and reads store records. `canon apply <file>` runs
  many create, update, supersede, and correct operations from NDJSON
  in one call.
- `orchestra handoff`, `orchestra view plan|status|verification`, and
  `orchestra brief <work-item>` print derived views. They write no
  files.
- `orchestra gate`, `orchestra land`, and `orchestra close` are the phase-end commands. `land` publishes from the phase worktree. `close` runs after the merge.
- `orchestra review-brief` builds the phase-end reviewer brief.
  `orchestra levels run`, `start`, `poll`, `collect`, `cancel`, and `record`
  run the checks that `[levels]` binds to a trigger and write their check-runs.
- `orchestra store path` prints the resolved store;
  `orchestra store run -- <args>` runs `canon` against it.
- `orchestra verify` judges a claim in `.tuner/manifest.json`.

Do not hardcode a plugin directory or a home checkout in a command.

## Reference fields

A payload field that names another record holds that record's
**subject**, never its `rec-…` id. This covers `effort`, `milestone`,
`phase`, `work_item`, `assignment`, `acceptance`, and each entry of
`depends_on`. For example, an execution-report sets
`"work_item":"<task-slug>"`.

`canon` checks every reference when it writes. A write fails when no
record of the target type has that subject. Write the target record
first. An empty string skips the check.

Pinned fields take a record id instead: `informed_by` and
`contradicted_by` (JSON arrays of ids). The check-run `criterion_id`
is a plain string, such as `{phase}-review` or `{phase}-suite`. A
check-run payload also includes `phase`, set to the phase subject the
run belongs to.

List fields are JSON arrays: `requirements`, `decisions`, `test_ids`,
`oracle_hashes`, `failing_node_ids`, `claim_ids`, `old_hashes`,
`new_hashes`, `depends_on`.

## First run in a work repo

A store is marked by `.canon/config.json`. If it exists, the store
is ready. Do not run `init` again.

If it does not exist, run this from the work repo:

```bash
canon init --schemas score,conductor,tuner
```

`canon init` needs a git repo. If cwd is not git, say so and stop. Do
not write a plan document or extra skill copies.

After you upgrade orchestra or tuner, bring the store schemas up
to date:

```bash
canon schemas sync
```

`canon` validates against the schema snapshots in
`.canon/schemas/`, not against the installed tools.

## Project policy

The root `orchestra.toml` is required for project policy. Its `[checks]`
section declares each check. Its `[levels]` section groups checks under a
trigger, a budget, and a gate:

```toml
[checks.test]
kind = "dynamic"
command = "pytest -q"

[levels.phase]
trigger = "phase-verify"
budget = 3600
checks = ["test"]
```

Do not waive a check. A human changes `[checks]` and `[levels]` in
`orchestra.toml`. Keep `.canon/config.json` for store format,
schema versions, backend, and related store mechanics.

## Store records and commits

Records are stored in the SQLite database outside the Git worktree.
Database writes are not Git changes and must not be staged or committed.
The config, binding, and schema snapshots under `.canon/` are versioned
metadata and should be committed with code changes when they change.

A record edited by hand, outside the runtime, fails validation:

```
record revision tamper detected: .canon/records/.../rec-....md
```

Fix that by redoing the edit through `canon update` rather than by
hand-patching the file.

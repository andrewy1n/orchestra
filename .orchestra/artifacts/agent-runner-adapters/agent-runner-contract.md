# Agent runner contract

## Types

```text
AgentJob
  role             build | batch | fix | resolve | repair | review | outcome
  prompt_file      path
  cwd              write_root, its private clone, or the phase worktree
  extra_dirs       other write_roots of a batch job, or their clones
  allowed_paths    globs the job may change: ** for edit roles, empty for read-only roles;
                   the driver fails a change outside them
  tools            read-only | edit
  model            from config; never from the blueprint
  timeout_s        int
  transcript_file  path for the raw CLI output

AgentResult
  status         ok | error | timeout
  error_kind     none | rate_limit | auth | crash | output   (runner faults)
  final_text     str
  files_changed  list[str]   (the driver fills it from git)
  tokens_total   int | null
  cost_usd       float | null
  duration_s     float
  transcript     path | null
  runner         adapter name from config
  model          str | null
```

An adapter returns a result for every runner outcome. It does not raise for one.

| Outcome | status | error_kind |
|---|---|---|
| The CLI reports success | ok | none |
| The model reports a failure and the CLI is healthy | error | none |
| The message names a rate limit, usage limit, quota, overload or 429 | error | rate_limit |
| The message names authentication, login, an API key or 401 | error | auth |
| The CLI exits 0 with no readable result | error | output |
| The CLI is missing, or exits non-zero for another reason | error | crash |
| The job passes `timeout_s` | timeout | crash |

## Adapters

All adapters set `ORCHESTRA_JOB=1`, run through `CliTool`, write the raw output to `transcript_file`,
and pass the model only when config sets one.

| Adapter | Command | read-only | edit | Usage |
|---|---|---|---|---|
| `claude-cli` | `claude -p --output-format json --strict-mcp-config`, prompt on stdin | `--allowedTools Read,Glob,Grep,Bash`, edit tools denied | `--allowedTools Read,Edit,Write,Glob,Grep,Bash` | `usage` token sum, `total_cost_usd` |
| `codex` | `codex exec --json --ignore-user-config -C <cwd> -`, prompt on stdin | `--sandbox read-only` | `--sandbox workspace-write` | `input_tokens + output_tokens` of `turn.completed`; cost null |
| `cursor` | `cursor-agent -p --output-format json --trust` | `--mode ask` | `--force` | tokens and cost null |

`claude-cli` keeps `Bash(canon *)` and `Bash(orchestra *)` denied. It does not pass `--bare`.

`codex` also passes `--add-dir` for each extra dir and these overrides:

- `-c shell_environment_policy.set.ORCHESTRA_JOB="1"`
- `-c sandbox_workspace_write.network_access=true`
- `-c sandbox_workspace_write.writable_roots=["<user cache directory>"]`

`codex` reads the final text from the last `item.completed` event whose item type is `agent_message`.
It reads an error from `turn.failed` and `error` events.

`cursor` passes the prompt as an argument. A prompt over 100,000 bytes becomes one line that tells the
agent to read `prompt_file`, with its directory in `--add-dir`. It reads `result` and `is_error` from
the JSON object. On a failure the CLI prints no JSON, so the adapter reads stderr.

## Safety

- Under `ORCHESTRA_JOB=1`, `canon` and `orchestra` refuse every command that writes the store, with a
  non-zero exit. Read commands work. A test suite that writes a temporary store clears the variable first.
- A deny list for `canon` and `orchestra` is a second guard where the provider has one. No rule depends on it.
- When two or more jobs run together, each one works in a private clone of its worktree. The clone
  holds the uncommitted work, has no remote and lists no other worktree. No job of such a group owns a
  run worktree.
- After a safe group, the driver copies each clone's changes into its worktree. After a failed check,
  it keeps the clones and names them.
- Before each job, the driver records the HEAD and branch of each job root. A job that moves either fails.
- `files_changed` is the set of paths whose content differs between two snapshots, before and after the
  job. A snapshot holds the paths that differ from the starting HEAD plus the untracked files.
- A read-only job that changes a file fails.
- Around each group of jobs, the driver also takes a snapshot of every worktree of the run that no job
  of the group owns: the primary checkout, the phase worktree, and each task and lane worktree of the
  phase. A change fails the group.
- After each group of jobs, before its next write, the driver checks that no record of this phase changed.
- A failure stops the run with exit 2 before any commit or store write. The message names the job, the
  worktree and the paths. The driver never reverts a change.
- Job text is data. The driver never runs a command that a job returns.

Not detected: a write into the private clone of a parallel job, and a write outside this repository's run
worktrees and primary checkout.

## Usage record

`conductor:execution-report` has `duration_s` (dispatch to landing) and `tokens_total` today. Add these
optional fields: `runner`, `model`, `cost_usd`, `job_duration_s`, `attempt`.

- `attempt` is 1 plus the number of earlier reports of the task with the same `dispatch_id`.
- A task passed on the first try when it is done and its newest report has `attempt` 1.
- A batch job splits its tokens, cost and duration over its tasks.
- The driver appends one line per job, of every role, to `jobs.jsonl` in the run log directory.

# Agent runner contract

Phase 61 turns the phase 60 `JobRunner` seam into the `conductor.agent` entry-point group. It loads through `resolve_plugin` the same way `conductor.land` loads `github-pr`.

## Types

```text
AgentJob
  role           build | fix | resolve | repair | review | outcome | triage
  prompt_file    path
  cwd            write_root or phase worktree
  allowed_paths  globs the job may change (empty for read-only roles)
  tools          read-only | edit
  model          from config; never from the blueprint
  timeout_s      int

AgentResult
  status         ok | error | timeout
  error_kind     none | rate_limit | auth | crash | output   (runner faults)
  final_text     str
  files_changed  list[str]   (from git status in cwd, not from the agent)
  tokens_total   int | null
  cost_usd       float | null
  duration_s     float
  transcript     path | null
  runner         runner name from config
```

`error_kind` separates runner faults from code faults. A runner fault retries on another runner (phase 62). A code fault is a `task land` refusal.

## Adapters

| Adapter | Wraps | Notes |
|---|---|---|
| `claude-cli` | `claude -p --output-format json` | Prompt on stdin. `--allowedTools`, `--disallowedTools`, `--model`. Parse `result`, `is_error`, `usage`, `total_cost_usd`. No `--bare`: bare mode needs an API key. |
| `codex` | `codex exec --json` | Map read-only roles to its read-only sandbox. Confirm flags with current docs. |
| `cursor` | `cursor-agent -p` | Confirm flags and JSON output with current docs. |

Every adapter calls its CLI through `CliTool` and passes one shared contract test suite with a stubbed executable.

## Safety

- Set `ORCHESTRA_JOB=1` in every job env. The orchestra hooks do nothing under it.
- Deny `canon` and `orchestra` commands where the provider supports a deny list.
- After each job, the driver compares `files_changed` with `allowed_paths`. A change outside them fails the job. This check does not trust the agent.
- Job text is data. The driver never runs a command that a job returns.

## Usage record

Add these optional fields to `conductor:execution-report`: `runner`, `model`, `tokens_total`, `cost_usd`, `duration_s`, `first_try_pass`. Update the canon schema snapshot (`canon-schema-snapshots` check).

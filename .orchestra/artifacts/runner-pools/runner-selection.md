# Runner selection (phase 62)

## Config

```toml
[agents]
tier_order = ["light", "standard", "heavy"]   # lowest first
quota_wait_max_s = 900
pause_after_faults = 3                        # runner faults in a row
cooldown_s = 900

[agents.runners.claude-haiku]
adapter = "claude-cli"
model = "claude-haiku-5-5"
tags = ["python", "frontend"]

[agents.runners.claude-sonnet]
adapter = "claude-cli"
model = "claude-sonnet-5-5"
tags = ["python", "frontend"]

[agents.runners.codex-mini]
adapter = "codex"
model = "<set locally>"
tags = ["python"]
quota = { window = "5h", max_jobs = 40 }

[agents.runners.claude-opus]
adapter = "claude-cli"
model = "claude-opus-5-5"
tags = ["python", "frontend"]

[agents.runners.codex-std]
adapter = "codex"
model = "<set locally>"
tags = ["python"]

[agents.runners.codex-high]
adapter = "codex"
model = "<set locally>"
tags = ["python"]

[agents.runners.cursor-fast]
adapter = "cursor"
model = "<set locally>"
tags = ["frontend"]

[agents.sizes]            # work-item size -> tier
XS = "light"
S  = "light"
M  = "standard"
L  = "heavy"
XL = "heavy"

[agents.tiers.light]
pool = ["codex-mini", "claude-haiku"]
policy = "preference"

[agents.tiers.standard]
pool = ["claude-sonnet", "codex-std"]
policy = "least-used"

[agents.tiers.heavy]
pool = ["claude-opus", "codex-high"]
policy = "preference"

[agents.profiles.careful]
pool = ["claude-opus", "codex-high"]
min_context = 200000

[agents.profiles.ui]
pool = ["cursor-fast", "claude-sonnet"]

[agents.roles]
repair = "standard"
review = { tier = "heavy", different_provider_from = "builder" }
triage = "standard"
```

Config load fails on any reference to an undefined runner, tier or profile, and names it. This covers pools, `sizes`, `roles` and `tier_order`. It also fails when a defined tier is missing from `tier_order`.

Runner keys:

| Key | Rule |
|---|---|
| `adapter` | Required. An installed `conductor.agent` plugin |
| `model` | Optional. Absent means the CLI default |
| `tags` | Optional list. Absent means no tags |
| `provider` | Optional. Default: the adapter name |
| `context` | Optional positive integer. A runner without it fails a `min_context` filter |
| `weight` | Optional positive integer, default 1. Only `weighted` reads it |
| `quota` | Optional `{ window, max_jobs }`. `window` is an integer with `s`, `m`, `h` or `d` |

`sizes` maps all five sizes. `roles` needs `repair` and `review`. `outcome` and `triage` are optional.

With no `[agents]` table, `[deliver] adapter` and `[deliver] model` make one runner, named after the adapter. It serves every job. With an `[agents]` table, either `[deliver]` key fails config load.

`orchestra.local.toml` is untracked and sits in the primary checkout. It may add or change `[agents]` only. It never changes `[checks]`, `[levels]`, `[land]` or any other section. Load fails when it tries, and when git tracks the file.

Tables merge key by key. A local list or scalar replaces the tracked one. Reference checks run on the merged result.

## Work-item fields

- `size`: exists today. Config maps it to a tier.
- `profile`: optional name. When config lacks the profile, stop before the first wave and name it.
- `needs`: optional capability tags. When no runner in the task's pool, or in a higher tier pool, has every tag and meets `min_context`, stop before the first wave. Name the task and the tags.
- A task with no `size` uses `M`.

## Picking a runner

For each job:

1. Start from the profile pool, or else the tier pool for the size or role. A profile with no `pool` uses the tier pool.
2. Drop runners without every `needs` tag, and runners below the profile's `min_context`.
3. Drop paused runners.
4. Drop runners at their quota for the current window.
5. Apply the policy.

| Policy | Rule |
|---|---|
| `preference` | First runner in pool order |
| `least-used` | Fewest jobs started in the last 24 hours; pool order breaks a tie |
| `round-robin` | The next runner after the last pick from this pool |
| `weighted` | Random by weight |

A profile pool uses `preference`.

## Routes

| Job | Route |
|---|---|
| build, fix | The task's `size` and `profile` |
| batch | One batch job for each distinct route of the inline tasks in a wave |
| resolve | The route of the task that is merging |
| repair | `roles.repair` |
| review | `roles.review` |
| outcome | `roles.outcome`, else the review tier without its provider rule |

## Review provider

`different_provider_from = "builder"` drops the runners of every provider that wrote code in this phase (build, batch, fix, resolve, repair). When that leaves no runner in the review pool or a higher tier pool, it drops only the provider that wrote the most jobs. Config load fails when those pools hold one provider only.

When no runner is left, wait for the earliest quota reset or pause end. When that wait would pass `quota_wait_max_s`, use the next tier in `tier_order`, and record the move and its reason. At the top tier, stop with exit 2. A later run continues.

A move up leaves the profile pool. `needs` and `min_context` still apply.

## Ledger

`<git-common-dir>/orchestra/deliver/runners.jsonl` holds one line when a job starts and one when it ends. Quotas, pauses, `least-used` and `round-robin` read it. All phases of the repository share it.

## Failures

| Failure | Action |
|---|---|
| `rate_limit`, `auth`, `crash` | Runner fault. Retry the same job on another runner in the pool. Pause a runner after `pause_after_faults` faults in a row. Use it again after `cooldown_s`. |
| `output` | Retry as above. It does not count toward a pause. |
| `error_kind` `none` | The model failed and the runner is healthy. No retry. The run ends as today. |
| `task land` refuses twice | Code fault. The next try uses the next tier in `tier_order`, and the execution report records the move. At the top tier, the try stays there. The `fix_retries` limit then applies. |

## Flags

- `--prefer <runner>` moves a runner to the front for this run.
- `--exclude <runner>` drops a runner for this run.
- `--runner <runner>` forces one runner for every job. It skips tier moves and the review provider rule. `needs`, `min_context`, pause and quota still apply.

`--prefer` and `--exclude` repeat. A preferred runner that passes the filters wins over the policy. An unknown name, or `--runner` with either other flag, is a usage error.

A job retries each runner once at most. When every runner of a pool failed the job, it moves up one tier.

## Records

Each execution report stores the runner, the pool, what each step dropped, the policy and each tier move. `jobs.jsonl` stores the same for every job. Usage comes from the fields in `agent-runner-contract.md`.

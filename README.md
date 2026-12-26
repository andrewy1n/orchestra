<h1 align="center">Orchestra</h1>

<p align="center">
  <strong>Conduct your coding agents, from first idea to finished software.</strong>
</p>

<p align="center">
  <a href="https://github.com/andrewy1n/orchestra/actions/workflows/ci.yml"><img alt="CI status" src="https://github.com/andrewy1n/orchestra/actions/workflows/ci.yml/badge.svg?branch=main"></a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/dashboard-dark.png">
    <img alt="The Orchestra dashboard. Two phases move from Plan to Close, and a second column lists the items that need a person." src="docs/assets/dashboard-light.png" width="900">
  </picture>
</p>

Coding agents can plan, write and review code. Orchestra is the layer above them that turns those
skills into a repeatable process. Each phase of work follows the same path: agree on the plan,
build it in parallel, and prove that it works before it ships. You keep using the agents you like,
such as Claude Code, Codex and Cursor.

Think of it as a software factory that runs like an orchestra. You choose the music. The plan is
the score, your agents are the musicians, and Orchestra conducts.

## Why Orchestra

- **The plan outlives the chat.** Plans and results are stored as records, so any session can
  continue the work.
- **Work runs in parallel.** Independent tasks run at the same time, each in its own Git worktree.
- **Every change is proven.** Your checks and a separate reviewer agent must pass on the same
  commit.
- **Use the agents you want.** Pick the agent and model for each size of task, and change them
  later.
- **You make the decisions.** Read the plan before any code exists. The dashboard shows what is
  running and what needs you.

## Quick start

You need Git, [uv](https://docs.astral.sh/uv/getting-started/installation/) and a coding agent.
To open pull requests, you also need the [GitHub CLI](https://cli.github.com/).

**1. Install Orchestra.** Run this in your project. The installer finds your agents and asks
before it writes anything.

```bash
uvx --from git+https://github.com/andrewy1n/orchestra orchestra install
```

**2. Choose your checks.** Preview the checks that Orchestra detects. Add `--write` to save
them to `orchestra.toml`.

```bash
orchestra levels init
```

Then tell Orchestra to open GitHub pull requests:

```toml
[land]
adapter = "github-pr"
```

**3. Ask your agent.** Run the skills in its chat:

```text
init      Set up this repo. The goal is self-serve billing.
align     Let's work out how usage-based invoices should behave.
plan      Write the plan for the invoices phase.
deliver   Build it.
```

For the Claude Code marketplace, Cursor and other hosts, see the [install guide](docs/install.md).

## How it works

```mermaid
flowchart LR
    align["align<br/>Agree on the approach"] --> plan["plan<br/>Write the contract"]
    plan --> deliver["deliver<br/>Build, review, check"]
    deliver --> ship["You approve<br/>Merge the proven work"]
    ship --> close["close<br/>Record the outcome"]
    deliver -- "repair" --> deliver
```

| Skill | What it does |
|---|---|
| `init` | Sets up a repo and its first goal |
| `align` | Talks through the approach, then outlines the phases. Optional |
| `plan` | Writes the contract and tasks for one phase, then stops for your review |
| `deliver` | Builds, reviews, checks and repairs the phase until it is ready for you |
| `close` | Records the outcome after the work merges |
| `triage-ideas` | Sorts the ideas you parked for later |
| `analyze-sessions` | Suggests workflow fixes from past sessions |
| `maintain` | Checks that the codebase's rules still help, and proposes a few fixes |

If `deliver` cannot finish, it stops and tells you what is missing. [Concepts](CONCEPTS.md) explains the terms.

## Web dashboard

Follow every phase and see what needs a decision. Run this from your project, with the path to
your Orchestra checkout:

```bash
~/orchestra/dashboard/bin/web
```

The [dashboard guide](docs/dashboard.md) covers multiple projects and running it as a service.
To reach it from your other devices, see
[private hosting](docs/guides/private-dashboard-hosting.md).

## Supported agents

| Agent | Install skills | Run `deliver` jobs |
|---|:---:|:---:|
| Claude Code | Yes | Yes |
| Cursor | Yes | Yes |
| Codex | Yes | Yes |
| OpenCode | Yes | |
| Gemini CLI | Yes | |
| GitHub Copilot | Yes | |
| Cline | Yes | |
| Windsurf | Yes | |

You can mix agents and models in one delivery. See [runner pools](docs/deliver.md#runner-pools).

## Documentation

| Guide | Read it to |
|---|---|
| [Install](docs/install.md) | Set up a host, change scope or uninstall |
| [Concepts](CONCEPTS.md) | Learn the terms |
| [Workflow](docs/workflow.md) | Use the skills, kinds of work and parked ideas |
| [Deliver](docs/deliver.md) | Configure runs, agents, sandboxing, review and merge |
| [Verification](docs/verification.md) | Define checks and read their evidence |
| [Planning artifacts](docs/planning-artifacts.md) | Attach designs and documents to a plan |
| [Dashboard](docs/dashboard.md) | Run the dashboard and choose its store |
| [CLI](docs/cli.md) | Look up a command |
| [Plugins](docs/plugins.md) | Extend Orchestra |

## Contributing

```bash
git clone https://github.com/andrewy1n/orchestra.git
cd orchestra
uv sync --group dev
uv run pytest -n auto tests/score
```

Read [Architecture](ARCHITECTURE.md) for the code map, [Design](DESIGN.md) for the reasoning and
[Testing](docs/testing.md) for the checks to run before you open a pull request.

## License

Orchestra is available under the [MIT License](LICENSE).

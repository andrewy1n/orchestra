# Install

## Quick install

The installer installs the orchestra and canon commands when they are missing.

```bash
uvx --from git+https://github.com/andrewy1n/orchestra orchestra install
```

Without uv, run the bootstrap script:

```bash
curl -fsSL https://raw.githubusercontent.com/andrewy1n/orchestra/main/install.sh | sh
```

### Claude Code

Run the quick install, then add the orchestra marketplace and plugin:

```bash
claude plugin marketplace add andrewy1n/orchestra
claude plugin install orchestra@orchestra -y
```

Install id is `orchestra@orchestra`. If a marketplace with that name
already points elsewhere: `claude plugin marketplace remove orchestra`
then add again.

### Cursor

Run the quick install. From a checkout, install the
Cursor host:

```bash
git clone https://github.com/andrewy1n/orchestra.git
cd orchestra
./bin/orchestra install --only cursor
```

Then reload Cursor. Or install from the repository URL in the Cursor plugin
flow.

### Codex / other Agent Skills hosts

Use the installer's skills profile when one exists: `npx skills add -a codex`
(or `-a gemini-cli`, `-a github-copilot`, `-a cline`, `-a windsurf`), as listed
under [Install with the CLI](#install-with-the-cli). The installer runs that
tail for a `kind: skills` row and records the profile in the registration.

To install by hand, copy or symlink each generated skill directory into the
host's skills directory: `align`, `plan`, `deliver`, `close`, `init`,
`triage-ideas`, `analyze-sessions`, and `maintain`. Every directory is
self-contained. Each skill gets the shared rules at run time from
`orchestra workflow brief`, so install orchestra and canon with
`uv tool install` ([CLI install](#cli-install)) so both are on PATH.

## Install with the CLI

The installer writes one host payload per provider. Native hosts get
`skills/` and their host-shaped files; `kind: skills` hosts
delegate to `npx skills add`. It is idempotent: one registration per host
per install scope, and a second run changes nothing.

With no host flags on an interactive terminal, `install` opens a
host-selection wizard. It lists every provider with project and global
detection, defaults to the detected hosts, and asks for scope and mode
before printing the plan and asking for confirmation. In a script or CI
run it selects the detected hosts instead. If no host is detected, it
exits 2 and asks for `--all`, `--only`, or `--interactive`.

### CLI install

Put the `orchestra` console script on PATH:

```bash
uv tool install "git+https://github.com/andrewy1n/orchestra.git@<ref>"
```

Replace `<ref>` with a branch, tag, or commit. The console script serves the
subcommands listed under [CLI](cli.md#cli). Host installs run from a checkout as
`./bin/orchestra install`, because the installer reads `skills/`,
`agents/`, and `hosts/` from that tree.

### From a checkout

Developers install the checkout in place:

```bash
uv tool install --editable ~/orchestra
```

### Host matrix

This table matches `installer/providers.json`. `Provider id` is the `--only`
value. A native host installs at the project root by default and at the
global root with `--global` or `--scope global`. A `kind: skills` host
delegates to the `npx skills add` profile in the last column; native hosts
have no profile. Run `./bin/orchestra install --list` to print the same
matrix with current project and global detection.

| Host | Provider id | Kind | Project root | Global root | Skills profile |
|---|---|---|---|---|---|
| Claude Code | `claude` | native | `.claude` | `.claude` | — |
| Cursor | `cursor` | native | `.cursor` | `.cursor` | — |
| OpenCode | `opencode` | native | `.opencode` | `.config/opencode` | — |
| Codex | `codex` | skills | `.codex` | `.codex` | `codex` |
| Gemini CLI | `gemini` | skills | `.gemini` | `.gemini` | `gemini-cli` |
| GitHub Copilot | `copilot` | skills | `.github` | `.copilot` | `github-copilot` |
| Cline | `cline` | skills | `.cline` | `.cline` | `cline` |
| Windsurf | `windsurf` | skills | `.windsurf` | `.codeium/windsurf` | `windsurf` |

### Hooks

Native hosts get optional session and edit hooks when their payload declares
them. Claude merges `SessionStart`, `PostToolUse`, and `Stop` hooks into
`.claude/settings.json` (or `~/.claude/settings.json` with `--global`), which
is where Claude reads project and user hooks. Cursor writes
`.cursor/hooks.json`, and OpenCode writes `plugins/plugin.js` under its root
(`.opencode/plugins/plugin.js` for a project install,
`~/.config/opencode/plugins/plugin.js` with `--global`). The OpenCode plugin
runs only the edit hook, so OpenCode sessions get no start or stop hook.
`orchestra hook-start` injects the handoff, and `orchestra hook-stop`
validates the store and blocks only on new errors. `hook-start` also starts a
resident server that keeps the validation modules imported. `hook-stop` sends
its input to that server, which takes about 0.06 s instead of about 0.1 s for a fresh
process. The server runs per user, per code version, and per baseline directory,
and it exits after an hour without a stop hook. If the server cannot start or
answer, the stop hook blocks and says why. It never falls back to a slow
in-process run. Set `ORCHESTRA_HOOK_SERVER=off` to run `hook-stop` in the
hook process. After a file edit,
`orchestra hook-edit` runs the edit checks and returns failures to the agent.
It never blocks the edit. Claude and OpenCode stop waiting for it after 120
seconds, so keep edit level budgets below that. A host payload that omits
hooks still installs cleanly: the skills call `orchestra handoff`
themselves when the handoff was not injected.

### Detect and choose

`--list` prints every provider with its project and global detection status
and writes nothing:

```bash
./bin/orchestra install --list
```

`install` with no host flags on a TTY launches the host-selection wizard. It
accepts provider numbers, ids, ranges, comma- or space-separated values,
`all`, or `quit`; a blank answer selects the detected hosts. It then asks
for project or global scope (default project) and symlink or copy mode
(default symlink), prints the full plan, and asks before writing.
`--interactive` forces the wizard without a TTY, and
`--non-interactive`/`--yes` suppresses prompts. With no host flags and no
TTY, the installer uses detected hosts; if none are detected it exits 2
with guidance and writes nothing.

```bash
./bin/orchestra install --interactive
./bin/orchestra install --yes --only claude
```

### Dry run first

Run a dry run before touching a host. It prints the plan and writes nothing:

```bash
./bin/orchestra install --all --dry-run
```

Then install one host, or every host with `--all`:

```bash
./bin/orchestra install --only claude
./bin/orchestra install --only cursor
./bin/orchestra install --only opencode
./bin/orchestra install --only codex
./bin/orchestra install --only gemini
./bin/orchestra install --only copilot
./bin/orchestra install --only cline
./bin/orchestra install --only windsurf
```

A `kind: skills` row runs its `npx skills add` tail instead. The installer
passes the checkout as the source, selects every skill, and adds `-g` for
`--global`:

```bash
npx skills add -a codex
npx skills add -a gemini-cli
npx skills add -a github-copilot
npx skills add -a cline
npx skills add -a windsurf
```

Each profile also gets `<checkout> -s '*' -y` after `add`.

`npx skills add` copies skills into `.agents/skills` under the install base.
In symlink mode (the default from a checkout) the installer then replaces each
copy it finds there with a symlink to `skills/<name>`. `--copy` keeps the
copies.

The installer checks `.agents/skills` and the host's own skills directory, such as
`~/.codeium/windsurf/skills`. It exits with an error that names any skill the
delegate did not install.

A missing or failing `npx` stops installation for that provider. After successful
delegation, the registration records the profile. `--uninstall` removes the
registration and leaves the profile managed by `npx skills`. To install the
allowlisted payload directly, select `kind: directory` in the provider matrix.

### Scope and flags

| Flag | Effect |
|---|---|
| `--only <id>` | Install one provider; repeat for more. Default is the detected hosts. |
| `--all` | Select every provider in the matrix. |
| `--list` | Print the matrix with project/global detection and write nothing. |
| `--scope <scope>` | Install into `project` (default) or `global` user directories. |
| `--global` | Alias for `--scope global`; cannot be combined with `--scope`. |
| `--interactive` | Force the wizard even when standard input is not a TTY. |
| `--non-interactive`, `--yes` | Never prompt; use explicit flags or detected hosts. |
| `--dry-run` | Print the plan and write nothing. |
| `--copy` | Copy the payload instead of symlinking to the checkout. |
| `--uninstall` | Remove exactly what the adapter registered. |
| `--home <dir>` | Redirect the whole install under DIR (tests, throwaway homes). |

The default is a project install with symlinks, so keep the checkout. Use
`--copy` for a standalone snapshot, `--scope global` or `--global` for the
user directories in the matrix, and `--uninstall` to remove what the
registration recorded:

```bash
./bin/orchestra install --only claude --copy
./bin/orchestra install --only claude --global
./bin/orchestra install --only claude --uninstall
```

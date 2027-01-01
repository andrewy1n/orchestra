# Web dashboard

`dashboard/bin/web` runs the web dashboard through `uv` for the repo of the
current directory. It serves the snapshot of the store on a loopback port.
Pass `--port N` to pick the port.

When `[land].adapter` is `github-pr`, the server reads pull request states with
one `gh pr list` call in the background and reuses the answer for 60 seconds.
A failed or missing `gh` shows the state as unknown.

## Pages

The sidebar shows icons. It shows the labels when the cursor or the keyboard focus is
in it. On a phone, the sidebar is a bar at the bottom of the screen.

| Page | Contents |
|---|---|
| Work | What needs you, active phases, and work to start next. A phase whose last run stopped appears in Needs you with the prompt that resumes it. A phase whose delivery runs now shows the step, the model and the current command or check. |
| Runs | The deliveries that run now, and the `orchestra deliver` runs of the last seven days, by phase. The side column shows the work of each model. |
| Shipped | Merged pull requests by day. A phase links to its phase page. The page covers the 200 newest pull requests and needs the `github-pr` land adapter. |
| Areas | The product areas and their efforts. |
| Ideas | Every current idea, by stage. Open ideas are Ready to promote, Needs research and Rough. Closed ideas are Promoted, Answered and Dismissed. |
| Repairs | Every repair, by stage. |
| Artifacts | The published artifact revisions. |

The Overview tab of a phase tells the story of its run, newest step first. The step that runs now
shows its conversation, or its checks with their live output. Select a step to read the full
conversation, the review findings or the output of each check.

## Hosting

To keep the dashboard on an always-on VM and reach it over Tailscale, follow
[Private dashboard hosting](guides/private-dashboard-hosting.md).

## Projects

One dashboard can serve many repos. Each repo keeps its own store. The registry at
`~/.canon/projects.json` lists the repos and gives each one a permanent id.

```bash
orchestra project add ~/code/billing
orchestra project add ~/code/web --id storefront --name "Storefront"
orchestra project list
orchestra project remove storefront
```

`add` registers the primary checkout, so you can run it from a worktree. The default id
comes from the directory name and does not change later. `add` refuses a repo without a
store, and a repo that shares its record database with a registered project. Two repos with
the same directory name share one global store. `remove` changes only the registry.

If you move a repo, remove the project and add it again with the same `--id`.

The dashboard serves the repo it starts in at `/` and each registered project at
`/p/<id>/`. The project selector appears when there is more than one project.
A project opens on its first request. A project that cannot open shows its error in the
selector, and the other projects keep working. You can register a project while the server
runs. If the dashboard starts outside a repo, `/` serves the first registered project that opens.

A project path always uses the store that the repo binds. It ignores `$CANON_STORE` and
`$ORCHESTRA_STORE`, which affect only the repo at `/`.

## Local dashboard service

On Linux or WSL with a running systemd user manager, install the dashboard
from the primary Orchestra checkout. Git, Node/npm, and uv must be on your
PATH. The service starts with your user manager and listens on loopback.

```bash
dashboard/bin/deploy install
dashboard/bin/deploy status
dashboard/bin/deploy update
dashboard/bin/deploy rollback
```

Open <http://localhost:8765/>. If a development server already uses that port,
stop it or pass `--port N` before the subcommand. Use the same port for all
commands for that installation.

`update` fetches `origin/main` and builds a wheel in an isolated checkout.
It starts the candidate on a temporary loopback port and checks that it
serves the built UI and can read Work. It then restarts the service on its
usual port and restores the previous release if that check fails again.
The service uses the primary checkout and Canon store selected during install.
Releases live under `$XDG_STATE_HOME/orchestra/dashboard` (default
`~/.local/state/orchestra/dashboard`). Deployments perform no Canon migration.

Run `dashboard/bin/deploy install --auto-update` to enable a user timer that
checks for merged changes about every five minutes. Rollback pauses automatic
updates. Run the same install command to resume them. The timer skips a
failed commit until `origin/main` changes. Run `dashboard/bin/deploy update`
to retry it manually. The open page continues to refresh plan and progress
data. Reload the page to pick up new dashboard code. View service logs with
`journalctl --user -u orchestra-dashboard-8765.service`.

## Store binding

The web launcher (and `orchestra store`) pick **one** store for the git
toplevel — local (`<toplevel>/.canon`) or global
(`~/.canon/<toplevel name>`), never both.

Resolution order:

1. A store path passed by the caller.
2. `$CANON_STORE` (a store directory).
3. `<toplevel>/.canon/store-binding.local.json` (gitignored override).
4. `<toplevel>/.canon/store-binding.json` (committed default).
5. Default: local if it has `config.json`, else global if it has
   `config.json`. If neither exists, opening the store fails.

Binding files are JSON: `{"store":"local"}` or `{"store":"global"}`.
A set binding that points at a path without `config.json` fails; it does
not fall through to the other store. This repository pins local in
`.canon/store-binding.json`.

`orchestra` phase-end verbs (`review-brief`, `gate`, `land`, `close`,
`levels`) take `--store` to name a store repo root. They resolve
the root from `--store`, then `$ORCHESTRA_STORE`, then the cwd. An
explicit `--store` or `$ORCHESTRA_STORE` beats `$CANON_STORE`: the verb
opens the store that root's binding names. It does not change the
process environment, so child commands see `$CANON_STORE` unchanged.

If a personal shell function wraps `canon` and forces
`--store ~/.canon/<name>`, it bypasses this binding for bare CLI
calls. Prefer `command canon`, or pass `--store` from the resolved
target.

The dashboard adds and edits ideas, and it dismisses them. It does not promote them. It
supports phase merge actions and repair sign-off.

Open Ideas to browse the ideas by stage, open or closed state, and area. The tabs, the
search and the area menu work together. New idea, with a plus icon, opens a form with
title, area, problem, success and question. Only the title is required. The form names
the group the idea will go to and what is still missing. A row has no button. Open its
page to act on it.
The page shows the problem, the success statement, the question, the answer, the pinned
research and the work that the idea became. The side column shows one main action, which is
the next step of the idea:

| Stage | Main action |
|---|---|
| Ready to promote | Promote. Choose one phase or a milestone. The dashboard copies a prompt for `align` that names the idea and the choice. |
| Needs research | Copy prompt. The prompt asks a session to research the question. |
| Rough | Finish idea. The page names the section that is missing. |
| Promoted, Answered, Dismissed | None. |

Promote and Copy prompt do not write a record. A browser that refuses the clipboard shows
the prompt as text. Finish idea, Edit, and a click on the title or a section start edit
mode on an open idea. The text stays in its present place. Save and Cancel take the place
of the main action, and the area becomes a menu. The stage follows the text. A background
refresh does not change the text under edit. Cancel restores the page. A save changes only
the title, area, problem, success and question. The question stays as text while the idea
has pinned research. Dismiss is the other write on the page. It runs the function behind
`orchestra idea dismiss`, and it returns the reason when the command refuses.

Each write needs the same authorization as a repair sign-off, and a JSON request. An empty
title, a title whose idea exists, an unknown or retired area, or a refused request writes
nothing, and the form keeps the text. An idea that is not open has no Edit control, and
its write is refused. An idea that changed after the edit started returns 409.

`POST /api/ideas` writes the idea through the function behind `orchestra idea open`, with
its area and no effort. `/api/ideas` lists the ideas, `/api/ideas/<subject>` returns one
idea and accepts the record id of an earlier version, `POST /api/ideas/<subject>/edit`
saves an edit from the revision the edit started from, and `POST /api/ideas/<subject>/dismiss`
dismisses it. An old `#/backlog/<effort>/<id>` link opens the idea page.

The milestone page, and each phase of the milestone, show the idea that the milestone came
from. A phase that has an idea of its own shows that idea too. Each link opens the idea
page.

Open Repairs to browse by stage, open or closed state, and area.
A repair awaiting sign-off shows the action on its detail page and in Work’s
Needs you list. Sign-off uses the same authorization as the merge action and
applies to the published phase head.

To clear a finding or correct a manual acceptance check, a session runs these
commands:

```bash
canon update --type tuner:finding --id <finding-id> \
  --expected-revision <revision> \
  --payload '{"needs":"none"}'

canon correct --type tuner:check-run --id <check-run-id> \
  --payload '{"signed_by":"<signer>"}'
```

The launcher finds `uv` in this order:

1. `$ORCHESTRA_UV`.
2. `uv` on `PATH`.
3. `~/.local/bin/uv`.

If the launcher finds no store or no `uv`, it prints the reason and exits.

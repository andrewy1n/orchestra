# dashboard/frontend

The browser dashboard for orchestra: a Vite + Svelte 5 + TypeScript + Tailwind
single-page app. It renders the JSON served by the FastAPI server in
`dashboard/backend/server/` (`GET /api/snapshot`). The dashboard supports idea promotion and dismissal, phase
merge actions, and repair sign-off.

## Commands

```
npm ci             # install locked dependencies
npm run dev        # Vite dev server on 127.0.0.1, proxying /api to FastAPI
npm run build      # production build into dist/ (served by dashboard/bin/web)
npm run lint       # Biome
npm test           # vitest
npm run check      # svelte-check, tsc, and generated API type check
npm run e2e        # Playwright; prepares locked dependencies and the production build
```

## Notes

- The dev server (`server.proxy` in `vite.config.ts`) forwards `/api` to the
  FastAPI server at `http://127.0.0.1:8765`; override with
  `DASHBOARD_API_TARGET`. Same-origin means the API never sends CORS headers.
- Isolated worktree previews use `orchestra dev up`. Each preview seeds a
  disposable demo or empty store and proxies to that worktree's API.
- Playwright and capture allocate a free loopback port when `E2E_PORT` is
  unset. An explicit `E2E_PORT` is bound strictly.
- Deep links open task details at `#/task/<id>` and phase details at
  `#/phase/<effort>/<phase>`.
- Before running Playwright locally, install Chromium with
  `npx playwright install --with-deps chromium`. Build the frontend first.

## Dashboard design

See [DESIGN.md](DESIGN.md) for the intent, the hard rules, the shared parts and the tokens.

The current pages work as follows.

Work puts phase progress first and keeps actions beside it on wider screens. Task and requirement
counts describe progress. Explicit gates appear as blockers, with draft check details in a panel.

Ideas groups results by type within an area. Each group starts with two ideas and expands on its
own. Search includes the full group.

A phase page opens on Overview: the task graph, the run story, a collapsible phase environment, and
for a done phase the deviations and deferred work. Contract, Plan and Proof hold the full text.
Work cards identify the phase branch. Review can start or open the phase app.

Keep Work, Areas and Ideas visible at every width. At 900 CSS pixels and below, put the contextual
navigation behind a disclosure above the page. Target 320 CSS pixels for
[reflow](https://www.w3.org/WAI/WCAG22/Understanding/reflow.html), and keep horizontal scrolling
local to content that needs two dimensions. Navigation and primary controls use 44-pixel targets on
a touch screen.

## Cursor Cloud

Cloud agents run [`scripts/cloud-agent-setup.sh`](../../scripts/cloud-agent-setup.sh)
from [`.cursor/environment.json`](../../.cursor/environment.json). That script
installs `uv` when needed, requires an existing Node 22, then runs
`UV_PYTHON=3.11 uv sync --locked --group dev` from the repo root, `npm ci`
and `npm run build` here, and installs Playwright Chromium. If a checkout is
missing those dependencies, run the same commands.
The cloud boot starts `dashboard/bin/web --port 8765` and Vite on port 5173.
Both listen on `127.0.0.1`. The API always uses loopback and ignores `--host`.
Use `uv run canon` and `uv run orchestra` for commands from the checkout.

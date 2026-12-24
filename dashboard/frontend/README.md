# dashboard/frontend

The browser dashboard for orchestra: a Vite + Svelte 5 + TypeScript + Tailwind
single-page app. It renders the JSON served by the FastAPI server in
`dashboard/backend/server/` (`GET /api/snapshot`, `POST /api/backlog`). The only write is idea promote and
dismiss.

## Commands

```
npm ci             # install locked dependencies
npm run dev        # Vite dev server on 127.0.0.1, proxying /api to FastAPI
npm run build      # production build into dist/ (served by dashboard/bin/web)
npm run lint       # Biome
npm test           # vitest
npm run check      # svelte-check, tsc, and generated API type check
npm run e2e        # Playwright
```

## Notes

- The dev server (`server.proxy` in `vite.config.ts`) forwards `/api` to the
  FastAPI server at `http://127.0.0.1:8765`; override with
  `DASHBOARD_API_TARGET`. Same-origin means the API never sends CORS headers.
- Deep links open task details at `#/task/<id>` and phase details at
  `#/phase/<effort>/<phase>`.
- Before running Playwright locally, install Chromium with
  `npx playwright install --with-deps chromium`. Build the frontend first.

## Dashboard design

Work puts phase progress first and keeps actions alongside it on wider screens.
Task and requirement counts describe progress. Explicit gates appear as blockers,
with draft check details in a panel. [Carbon dashboard
guidance](https://carbon-website-git-pictograms-docs.carbon-design-system.vercel.app/data-visualization/dashboards)

Ideas scopes the backlog by area and groups results by type. Each group starts
with two ideas and can expand independently. Search includes the full group.

Keep Work, Areas and Ideas visible at every width. At 900 CSS pixels and below,
put the contextual navigation behind a disclosure above the page. Target
320 CSS pixels for reflow and keep horizontal scrolling local to content
that requires two dimensions. [W3C reflow guidance](https://www.w3.org/WAI/WCAG22/Understanding/reflow.html)

Use the shared Inter type scale and theme tokens in `src/app.css`. Dark is the
default appearance. Keep controls neutral. Progress uses the muted
`--stage-done` and `--stage-now` tokens. Use muted red for an actual block or
failure. Pair status color with a label or icon. Pointer-coarse navigation
and primary controls use 44-pixel targets. Work, Ideas and phase details
show layout-shaped placeholders after a brief delay on the initial read.

Pages share the parts in `src/lib/screens/shared.css`. Page titles, section
headings and descriptive text sit directly on the page. Use `SectionHeading`
for a section and separate sections with space, not lines. Use `surface` for a
discrete item or one list, and do not nest surfaces. Use `surface-band` for a
surface's title row and `control` for a text field or select.

A phase page opens on Overview: the task graph, the timeline, and for a done
phase the deviations and deferred work. Contract, Plan and Proof hold the full
text. Use `LinkPeek` for a hover panel on a link and `Peek` for a panel behind
a button. A panel repeats or shortens detail. Its link opens the full page.

## Cursor Cloud

From the repo root, run `UV_PYTHON=3.10 uv sync --locked --group dev`.
Run `npm ci` here with Node 22 to match CI. The cloud boot starts
`dashboard/bin/web --port 8765` and Vite on port 5173. Both listen on
`127.0.0.1`. The API always uses loopback and ignores `--host`.
Use `uv run canon` and `uv run orchestra` for commands from the checkout.

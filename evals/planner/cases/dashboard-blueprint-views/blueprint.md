## Contract

### Requirements

- **R1:** The phase page of a blueprint phase shows the title, a six-step stepper (plan, build, verify, land, merge, close) from `progress.stages`, a Next line, and a PR badge with state and number. A blocked stage shows in the failure tone. A Draft PR shows its blockers in a card under the stepper. A done phase shows an Outcome card with Landed, and Deviations and Deferred as collapsible lists.
- **R2:** The phase page of a blueprint phase has four tabs: Contract, Plan, Build, and Proof. Contract lists each requirement with its status, text, proof intent, and work items, then the non-goals, the diagrams, and the pinned artifacts. Plan shows the Implementation Plan. Build shows the waves with their work items and status, then each repair round with its outcome and revisions. Proof shows the checks at the head revision and the PR state, or a note when no check exists at the head.
- **R3:** The default tab follows the current stage: Build for build and verify, Proof for land, merge, and close before the phase is done, and Contract otherwise. A tab in the URL overrides the default.
- **R4:** `GET /api/artifact?effort=&phase=&path=` serves a file only when the active blueprint of the phase lists that path. It reads the phase worktree before the merge and `main` after it. Every other path gets a 404. Each response carries `Content-Security-Policy: sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:` and `X-Content-Type-Options: nosniff`. The page opens an HTML artifact in an `iframe` with `sandbox="allow-scripts"` and no `allow-same-origin`.
- **R5:** A ` ```mermaid ` block in a blueprint section and a pinned `.mmd` artifact render as a diagram in the current theme. The page loads Mermaid with a dynamic import only when it shows a diagram.
- **R6:** The effort page shows each milestone with its Exit criteria, each marked met or not recorded, and a count of met criteria. Under each milestone it lists the phases, newest first. A phase with an Outcome shows its Landed text. A done phase without an Outcome says that it closed before Outcomes existed. Each phase links to its phase page.
- **R7:** Needs you shows one row per item: a label for the kind, the effort and phase, the text, a link to the phase, and a Copy prompt button.
- **R8:** A phase without a blueprint shows its phase body, specification, and design as read-only sections, with no tabs and no requirement status.
- **R9:** The requirement page, the `/api/requirement` endpoint and its loader, the decisions tab and the decision log in `/api/phase`, the overview, spec, design, evidence, and tasks phase tabs, and the old status, task-count, awaiting sign-off, and requirement chips are gone.
- **R10:** The phase page, effort page, and Needs you work in light and dark themes and at 1280 px and 390 px widths with no horizontal page scroll.

### Proof intent

- R1: Vitest for the phase header model over draft, open, merged, blocked, and done payloads. Playwright on a seeded blueprint phase checks the stepper, the PR badge, and the Outcome card.
- R2: Vitest for each tab model. Playwright opens each tab on the seeded phase and checks requirements, the Implementation Plan, waves with a repair round, and head checks.
- R3: Vitest for the default tab of each stage, done state, and URL tab.
- R4: Pytest through the FastAPI app: a listed path returns its bytes and both headers; an unlisted, absolute, or `..` path returns 404; a done phase reads from `main`; an open phase reads from its worktree. Playwright checks that a script in the HTML artifact cannot read `/api/token`.
- R5: Vitest checks that a page with no diagram does not import Mermaid. Playwright checks that a mermaid block renders an `svg` in both themes.
- R6: Vitest for the milestone model. Playwright on the seeded effort checks criteria marks, the count, and the Outcome text.
- R7: Existing Needs you tests, extended for the kind label. Playwright copies a prompt.
- R8: Playwright on a seeded phase without a blueprint checks the three sections and no tabs.
- R9: Pytest checks that `/api/requirement` returns 404 and that the OpenAPI schema has no `RequirementResponse` or `DecisionLog`. A search of `dashboard/` finds no retired tab name or requirement route.
- R10: Playwright runs each page in both themes at both widths and asserts that `scrollWidth` does not exceed `clientWidth`.

### Non-goals

- New record types, schema changes, or changes to `orchestra.canon`.
- Changes to `orchestra handoff`, the session hook, or the Needs you kinds and their order.
- Changes to the stage model, requirement status, gate, or land.
- Edits or actions from the dashboard beyond Copy prompt.
- Artifact versions, diffs, or serving files that the blueprint does not list.

## Implementation Plan

### Touchpoints

- `dashboard/backend/server/app.py`, `service.py`, `schemas.py`
- `dashboard/backend/phase.py`
- `dashboard/backend/artifact.py` (new)
- `orchestra/tools/artifacts.py`
- `dashboard/frontend/openapi.json`, `src/api-types.ts`
- `dashboard/frontend/src/lib/screens/PhasePage.svelte`, `PhaseProgress.svelte`, `Home.svelte`, `NeedsRows.svelte`
- `dashboard/frontend/src/lib/screens/phase/` (new tab components)
- `dashboard/frontend/src/lib/state/phase.svelte.ts`, `src/phaseChrome.ts`, `src/detailView.ts`, `src/detail.ts`, `src/router.ts`, `src/markdown.ts`
- `dashboard/frontend/package.json` (Mermaid)
- `dashboard/frontend/e2e/serve.py` and new specs
- `tests/dashboard/`

### Local decisions

- The artifact endpoint reuses `_resolve_pinned` from `orchestra/tools/artifacts.py` for the path rules. After the merge it reads bytes with `Git.show_bytes("main", path)`, because the primary checkout can be on another branch.
- "After the merge" means the phase is done or its PR state is `merged`.
- The CSP `sandbox` header gives the artifact an opaque origin even when someone opens its URL directly. The `iframe` sandbox does the same inside the page. Both are needed.
- `/api/phase` keeps `spec_body` and `design_body` for R8. It drops `tabs` and `decisions`; the frontend decides the tabs from `blueprint`.
- Tab content lives in one component per tab under `lib/screens/phase/`.
- The last phase of `blueprint-workflow` lists, under `### Met exit criteria` in its Outcome, each milestone Exit criterion that holds, including criteria from phases without an Outcome.

### Risks and open questions

- Mermaid adds a large chunk. The dynamic import keeps it out of the main bundle; check the build output.
- Removing the requirement route breaks old `#/requirement/...` links. The router sends them to the phase page.
- Many existing frontend tests name the retired tabs and chips. Delete the tests for removed behavior, and do not weaken the others.
- The PR state comes from `gh` in the background. Without it, the badge shows the fallback from `blueprint-read-models`.

## Architecture Updates

none

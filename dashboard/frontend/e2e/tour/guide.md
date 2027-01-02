# Tour script guide

A tour script is a TypeScript file under `.suite/tour/`. It is evidence for one
phase, not a committed test. Run it with `npm run tour` from
`dashboard/frontend`. Orchestra sets `ORCHESTRA_TOUR_SCRIPT`,
`ORCHESTRA_TOUR_TREE`, `ORCHESTRA_TOUR_REVISION` (`base` or `head`) and
`ORCHESTRA_TOUR_OUT`.

## Helpers

Import `scenario`, `seed`, `page` and `show` from
`dashboard/frontend/e2e/tour/helpers.ts`. A script under `.suite/tour/` uses
that path relative to the script file.

```ts
import {
	page,
	scenario,
	seed,
	show,
} from "../../dashboard/frontend/e2e/tour/helpers.ts";

export default [
	scenario(
		"review-refused",
		"The Review tab refuses a merge after the head moves.",
		async () => {
			await seed({ review: "refused" });
			await page.goto("/#/phase/e2e-bp/bp-build/tab/review");
			await page
				.locator("[data-review-ci]")
				.first()
				.waitFor({ timeout: 4_000 });
			await show("review");
		},
	),
];
```

- `scenario(id, sentence, steps)` declares one scenario. Use the ID and sentence
  from the blueprint. Add `{ new: true }` before `steps` when the screen does
  not exist at the merge base.
- `page` is the Playwright page for the current run. Set short, explicit
  timeouts on actions and waits.
- `show(name)` saves a stable PNG of the named state at the current width. Use
  1 to 3 named images for a scenario and give each one a clear lowercase name.
- `seed({ operations, files, live, review })` runs before the scenario's page
  loads. `operations` is a list of Canon operations. `files` writes files under
  the fixture store root. `live` sets `"agent"`, `"checks"` or `null`.
  `review` sets a fixture review state such as `"blocked"` or `"refused"`.
  `seed` calls the existing fixture endpoints and never changes repository
  files.

## Rules

- Only use fixture state that the merge base and HEAD both understand, unless
  the scenario has the `new` mark.
- Each scenario runs at 1280 pixels with a video clip and once at 390 pixels
  without a clip. Each run gets a fresh store.
- All clips together must stay within `WALKTHROUGH_LIMIT_SECONDS`.
- A failed step ends its scenario with an error and a failure screenshot. The
  other scenarios still run.
- Do not commit a tour script, except the committed example.
- Start from the committed example in `e2e/tour/example.ts`. Run
  `npm run tour:example` to check the helpers end to end.

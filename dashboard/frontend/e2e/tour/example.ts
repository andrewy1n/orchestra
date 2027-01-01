import { page, scenario, seed, show } from "./helpers.ts";

export default [
	scenario(
		"refused-review",
		"The Review tab refuses a merge after the head moves.",
		async () => {
			await seed({
				operations: [
					{
						op: "create",
						type: "composer:idea",
						subject: "tour-example",
						payload: { status: "open", kind: "deliver" },
						body: "A state created by the tour example.",
					},
				],
				files: { "tour-example.txt": "written by the tour example\n" },
				review: "refused",
			});
			await page.goto("/#/phase/e2e-bp/bp-build/tab/review");
			await page
				.locator("[data-review-ci]")
				.first()
				.waitFor({ state: "visible", timeout: 10_000 });
			await show("review");
		},
	),
];

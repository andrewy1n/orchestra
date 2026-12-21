import { expect, type Page, test } from "@playwright/test";
import type { ArtifactHistoryRevision } from "../src/api-types.js";

async function initialRevision(page: Page, subject: string): Promise<string> {
	const response = await page.request.get("/api/artifacts/history", {
		params: { subject },
	});
	await expect(response).toBeOK();
	const history: ArtifactHistoryRevision[] = await response.json();
	expect(history).toHaveLength(1);
	return history[0].summary.id;
}

async function publish(page: Page, subject: string, revision: string) {
	const response = await page.request.post(`/__e2e__/publish/${subject}`, {
		params: { revision },
	});
	await expect(response).toBeOK();
	const published: { revision: string } = await response.json();
	return published.revision;
}

async function fitsViewport(page: Page): Promise<void> {
	await expect
		.poll(() =>
			page.evaluate(
				() => document.documentElement.scrollWidth - window.innerWidth,
			),
		)
		.toBeLessThanOrEqual(0);
}

test("library filters round trip in the hash and a publish refreshes the library", async ({
	page,
}) => {
	await page.setViewportSize({ width: 390, height: 844 });
	await page.goto("/#/ideas");
	await page.getByRole("link", { name: "Artifacts", exact: true }).click();
	await expect(
		page.getByRole("link", { name: "gallery-live draft" }),
	).toBeVisible();
	await fitsViewport(page);
	await page.getByRole("searchbox").fill("gallery-live");
	await page.getByLabel("Format").selectOption("text");
	await page.getByLabel("Context").selectOption("unlinked");
	await page.getByRole("button", { name: "List", exact: true }).click();
	await expect(page).toHaveURL(
		/#\/artifacts\?q=gallery-live&format=text&context=unlinked&view=list$/,
	);
	await page.reload();
	await expect(
		page.getByRole("cell", { name: "gallery-live draft" }),
	).toBeVisible();
	await fitsViewport(page);

	await publish(
		page,
		"gallery-live",
		await initialRevision(page, "gallery-live"),
	);
	await expect(
		page.getByRole("link", { name: "gallery-live update" }),
	).toBeVisible();
	await expect(
		page.getByRole("cell", { name: "2", exact: true }),
	).toBeVisible();
	await page.getByRole("link", { name: "gallery-live update" }).click();
	await expect(
		page.getByRole("heading", { name: "gallery-live update" }),
	).toBeVisible();
	await expect(page).toHaveURL(/#\/artifacts\/gallery-live$/);
});

test("an exact revision stays selected and can compare against a newly published revision", async ({
	page,
}) => {
	const first = await initialRevision(page, "history-live");
	const exact = `#/artifacts/history-live/${first}`;
	await page.setViewportSize({ width: 390, height: 844 });
	await page.goto(`/${exact}`);
	await expect(
		page.getByRole("heading", { name: "history-live draft" }),
	).toBeVisible();
	await expect(page.getByRole("heading", { name: "Used by" })).toBeVisible();

	const latest = await publish(page, "history-live", first);
	const comparison = `#/artifacts/history-live/compare/${first}/${latest}`;
	await expect(
		page.getByRole("link", { name: "Open latest r2" }),
	).toBeVisible();
	await expect(
		page.getByRole("link", { name: /Compare r1 with r2/ }),
	).toHaveAttribute("href", comparison);
	await expect(
		page.getByRole("heading", { name: "history-live draft" }),
	).toBeVisible();
	expect(new URL(page.url()).hash).toBe(exact);
	await fitsViewport(page);
	await page.getByRole("checkbox", { name: "Compare r2" }).check();
	await page.getByRole("checkbox", { name: "Compare r1" }).check();
	await page.getByRole("link", { name: "Compare selected" }).click();
	expect(new URL(page.url()).hash).toBe(comparison);
	await expect(
		page.getByRole("heading", { name: "Compare r1 with r2" }),
	).toBeVisible();
	await expect(page.getByText("+ update", { exact: true })).toBeVisible();
	await page.getByRole("button", { name: "Side by side" }).click();
	await expect(
		page.getByRole("heading", { name: "history-live update, r2" }),
	).toBeVisible();
	await fitsViewport(page);
});

test("unknown subjects and revisions retain the requested URL and name the missing item", async ({
	page,
}) => {
	await page.goto("/#/artifacts/missing-subject");
	await expect(page.locator("main").getByRole("alert")).toHaveText(
		'Artifact "missing-subject" was not found.',
	);
	await expect(page).toHaveURL(/\/missing-subject$/);
	await page.goto("/#/artifacts/plan.v1/missing-revision");
	await expect(page.locator("main").getByRole("alert")).toContainText(
		"missing-revision",
	);
	await expect(page).toHaveURL(/\/missing-revision$/);
	const base = await initialRevision(page, "fixture-json");
	await page.goto(`/#/artifacts/fixture-json/compare/${base}/missing-head`);
	await expect(page.locator("main").getByRole("alert")).toContainText(
		"missing-head",
	);
	await expect(page).toHaveURL(/\/missing-head$/);
});

async function edges(page: Page, scope: string) {
	return page.locator(`${scope} .image-stage`).evaluate((stage) => {
		const image = stage.querySelector("img");
		if (!image) throw new Error("no image");
		const offsets = () => {
			const box = stage.getBoundingClientRect();
			const drawn = image.getBoundingClientRect();
			return {
				left: drawn.left - box.left,
				right: box.left + stage.clientWidth - drawn.right,
				top: drawn.top - box.top,
				bottom: box.top + stage.clientHeight - drawn.bottom,
			};
		};
		stage.scrollTo(0, 0);
		const start = offsets();
		stage.scrollTo(stage.scrollWidth, stage.scrollHeight);
		const end = offsets();
		const drawn = image.getBoundingClientRect();
		return {
			width: drawn.width,
			x: {
				overflows: drawn.width > stage.clientWidth + 1,
				start: start.left,
				end: end.right,
			},
			y: {
				overflows: drawn.height > stage.clientHeight + 1,
				start: start.top,
				end: end.bottom,
			},
		};
	});
}

for (const width of [390, 1280]) {
	for (const subject of ["fixture-png", "fixture-mmd"]) {
		for (const fullscreen of [false, true]) {
			test(`zoomed ${subject} stays scrollable to every edge at ${width}px${fullscreen ? " in fullscreen" : ""}`, async ({
				page,
			}) => {
				await page.setViewportSize({ width, height: 844 });
				await page.goto(`/#/artifacts/${subject}`);
				const main = page.locator("main");
				await expect(main.locator(".image-stage img")).toBeVisible();
				if (fullscreen)
					await main.getByRole("button", { name: "Fullscreen" }).click();
				const scope = fullscreen ? "main dialog" : "main .stage";
				const controls = fullscreen ? page.getByRole("dialog") : main;
				await expect
					.poll(async () => (await edges(page, scope)).width)
					.toBeGreaterThan(100);
				const fitted = (await edges(page, scope)).width;
				for (const [step, label] of [
					[1.25, "125%"],
					[1.5625, "156%"],
				] as const) {
					await controls.getByRole("button", { name: "Zoom in" }).click();
					await expect(controls.getByLabel("Zoom level")).toHaveText(label);
					await expect
						.poll(async () => (await edges(page, scope)).width)
						.toBeCloseTo(fitted * step, -0.5);
					const measured = await edges(page, scope);
					for (const axis of [measured.x, measured.y]) {
						if (axis.overflows) {
							expect(Math.abs(axis.start)).toBeLessThanOrEqual(1);
							expect(Math.abs(axis.end)).toBeLessThanOrEqual(1);
						} else {
							expect(axis.start).toBeGreaterThanOrEqual(-0.5);
							expect(Math.abs(axis.start - axis.end)).toBeLessThanOrEqual(1);
						}
					}
				}
			});
		}
	}
}

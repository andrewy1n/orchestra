import { expect, type Page, test } from "@playwright/test";
import type {
	ArtifactCompareResponse,
	ArtifactHistoryRevision,
} from "../src/api-types.js";

const subject = "review.v1";
const first: ArtifactHistoryRevision = {
	summary: {
		id: "rec-first",
		title: "Review draft",
		format: "text",
		recorded_at: "2026-01-01T00:00:00Z",
		digest: "sha256:first",
		byte_count: 5,
	},
	ordinal: 1,
	latest: true,
	content_changed: true,
	efforts: ["dashboard"],
	phases: ["library"],
	ideas: [],
	pinned_by: [
		{ effort: "dashboard", phase: "library", revisions: ["rec-first"] },
	],
};
const second: ArtifactHistoryRevision = {
	...first,
	summary: {
		...first.summary,
		id: "rec-second",
		title: "Review update",
		digest: "sha256:second",
		byte_count: 6,
	},
	ordinal: 2,
	pinned_by: [],
};

async function fixtures(page: Page): Promise<() => void> {
	let history = [first];
	let token = "initial";
	await page.route("**/api/events", (route) =>
		route.fulfill({
			contentType: "text/event-stream",
			body: `retry: 100\ndata: ${token}\n\n`,
		}),
	);
	await page.route("**/api/snapshot", (route) =>
		route.fulfill({
			json: { token, generated_at: "2026-01-01T00:00:00Z", efforts: [] },
		}),
	);
	await page.route("**/api/artifacts", (route) =>
		route.fulfill({
			json: [
				{
					...first,
					subject,
					latest: history[0]?.summary,
					revision_count: history.length,
				},
			],
		}),
	);
	await page.route("**/api/artifacts/history?*", (route) => {
		const requested = new URL(route.request().url()).searchParams.get(
			"subject",
		);
		return requested === subject
			? route.fulfill({ json: history })
			: route.fulfill({ status: 404, json: { error: "Unknown artifact" } });
	});
	await page.route("**/api/artifacts/content?*", (route) => {
		const id = new URL(route.request().url()).searchParams.get("revision");
		return route.fulfill({
			contentType: "text/plain",
			body: id === first.summary.id ? "draft" : "update",
		});
	});
	const comparison: ArtifactCompareResponse = {
		subject,
		base: first.summary,
		head: second.summary,
		mode: "text",
		identical: false,
		added: 1,
		removed: 1,
		hunks: [
			{
				base_start: 1,
				base_count: 1,
				head_start: 1,
				head_count: 1,
				lines: [
					{ kind: "remove", text: "draft" },
					{ kind: "add", text: "update" },
				],
			},
		],
	};
	await page.route("**/api/artifacts/compare?*", (route) =>
		route.fulfill({ json: comparison }),
	);
	return () => {
		history = [second, { ...first, latest: false }];
		token = "published";
	};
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
	const publish = await fixtures(page);
	await page.setViewportSize({ width: 390, height: 844 });
	await page.goto("/#/ideas");
	await page.getByRole("link", { name: "Artifacts", exact: true }).click();
	await expect(page.getByRole("link", { name: "Review draft" })).toBeVisible();
	await fitsViewport(page);
	await page.getByRole("searchbox").fill("dashboard");
	await page.getByLabel("Format").selectOption("text");
	await page.getByLabel("Context").selectOption("pinned");
	await page.getByRole("button", { name: "List", exact: true }).click();
	await expect(page).toHaveURL(
		/#\/artifacts\?q=dashboard&format=text&context=pinned&view=list$/,
	);
	await page.reload();
	await expect(page.getByRole("cell", { name: "Review draft" })).toBeVisible();
	await fitsViewport(page);
	publish();
	await expect(page.getByRole("link", { name: "Review update" })).toBeVisible();
	await expect(
		page.getByRole("cell", { name: "2", exact: true }),
	).toBeVisible();
	await page.getByRole("link", { name: "Review update" }).click();
	await expect(
		page.getByRole("heading", { name: "Review update" }),
	).toBeVisible();
	await expect(page).toHaveURL(/#\/artifacts\/review\.v1$/);
});

test("an exact revision stays selected and can compare against a newly published revision", async ({
	page,
}) => {
	const publish = await fixtures(page);
	await page.setViewportSize({ width: 390, height: 844 });
	await page.goto("/#/artifacts/review.v1/rec-first");
	await expect(
		page.getByRole("heading", { name: "Review draft" }),
	).toBeVisible();
	await expect(page.getByText("Pinned", { exact: true })).toBeVisible();
	await expect(page.getByRole("heading", { name: "Used by" })).toBeVisible();
	publish();
	await expect(
		page.getByRole("link", { name: "Open latest r2" }),
	).toBeVisible();
	await expect(
		page.getByRole("heading", { name: "Review draft" }),
	).toBeVisible();
	await expect(page).toHaveURL(/\/rec-first$/);
	await fitsViewport(page);
	await page.getByRole("checkbox", { name: "Compare r2" }).check();
	await page.getByRole("checkbox", { name: "Compare r1" }).check();
	await page.getByRole("link", { name: "Compare selected" }).click();
	await expect(page).toHaveURL(/\/compare\/rec-first\/rec-second$/);
	await expect(
		page.getByRole("heading", { name: "Compare r1 with r2" }),
	).toBeVisible();
	await expect(page.getByText("+ update", { exact: true })).toBeVisible();
	await page.getByRole("button", { name: "Side by side" }).click();
	await expect(
		page.getByRole("heading", { name: "Review update, r2" }),
	).toBeVisible();
	await fitsViewport(page);
});

test("unknown subjects and revisions retain the requested URL and name the missing item", async ({
	page,
}) => {
	await fixtures(page);
	await page.goto("/#/artifacts/missing-subject");
	await expect(page.getByRole("alert")).toContainText("missing-subject");
	await expect(page).toHaveURL(/\/missing-subject$/);
	await page.goto("/#/artifacts/review.v1/missing-revision");
	await expect(page.getByRole("alert")).toContainText("missing-revision");
	await expect(page).toHaveURL(/\/missing-revision$/);
	await page.goto("/#/artifacts/review.v1/compare/rec-first/missing-head");
	await expect(page.getByRole("alert")).toContainText("missing-head");
	await expect(page).toHaveURL(/\/missing-head$/);
});

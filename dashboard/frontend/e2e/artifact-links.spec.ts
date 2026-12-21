import { expect, type Page, test } from "@playwright/test";
import type {
	ArtifactLibraryEntry,
	ArtifactRevisionSummary,
} from "../src/api-types.js";

const subject = "plan.v1";
const pinned = "rec-plan-1";
const latest = "rec-plan-2";

function summary(id: string, title: string): ArtifactRevisionSummary {
	return {
		id,
		title,
		format: "text",
		recorded_at: "2026-01-01T00:00:00Z",
		digest: `sha256:${id}`,
		byte_count: 4,
	};
}

const entry: ArtifactLibraryEntry = {
	subject,
	latest: summary(latest, "Plan update"),
	revision_count: 2,
	ideas: ["linked idea"],
	efforts: ["e2e-alpha"],
	phases: ["e2e-phase"],
	pinned_by: [{ effort: "e2e-alpha", phase: "e2e-phase", revisions: [pinned] }],
};

async function stubLibrary(page: Page): Promise<void> {
	await page.route("**/api/artifacts", (route) =>
		route.fulfill({ json: [entry] }),
	);
	await page.route("**/api/artifacts/history?*", (route) =>
		route.fulfill({
			json: [
				{
					ordinal: 2,
					summary: entry.latest,
					ideas: entry.ideas,
					efforts: entry.efforts,
					phases: entry.phases,
					latest: true,
					content_changed: true,
					pinned_by: [],
				},
				{
					ordinal: 1,
					summary: summary(pinned, "Plan draft"),
					ideas: entry.ideas,
					efforts: entry.efforts,
					phases: entry.phases,
					latest: false,
					content_changed: true,
					pinned_by: entry.pinned_by,
				},
			],
		}),
	);
	await page.route("**/api/artifacts/content?*", (route) => {
		const id = new URL(route.request().url()).searchParams.get("revision");
		return route.fulfill({
			contentType: "text/plain",
			body: id === pinned ? "old" : "new",
		});
	});
}

test("a contract pin opens its exact revision and compares with the latest", async ({
	page,
}) => {
	await stubLibrary(page);
	await page.route("**/api/phase?*", async (route) => {
		const response = await route.fetch();
		const payload = await response.json();
		payload.detail.blueprint.artifact_pins = [
			{
				revision: pinned,
				subject,
				title: "Plan draft",
				format: "text",
				latest_revision: latest,
			},
		];
		await route.fulfill({ response, json: payload });
	});
	await page.goto("/#/phase/e2e-alpha/e2e-phase/tab/contract");
	const row = page.locator(`[data-artifact-pin="${pinned}"]`);
	await expect(row.locator("[data-pin-newer]")).toHaveText("r2 is newer");
	await row.getByRole("link", { name: "Compare with latest" }).click();
	await expect(page).toHaveURL(
		new RegExp(`#/artifacts/plan\\.v1/compare/${pinned}/${latest}$`),
	);
	await page.goBack();
	await row.getByRole("link", { name: "Plan draft" }).click();
	await expect(page).toHaveURL(new RegExp(`#/artifacts/plan\\.v1/${pinned}$`));
	await expect(page.getByRole("heading", { name: "Plan draft" })).toBeVisible();
});

test("an idea overlay lists linked artifacts and opens the latest revision", async ({
	page,
}) => {
	await stubLibrary(page);
	await page.route("**/api/backlog?*", (route) =>
		route.fulfill({
			json: {
				item: {
					id: "rec-idea",
					subject: "linked idea",
					text: "Linked idea",
					body: "",
					status: "open",
					source: "",
					kind: "",
					area: "",
					state: "open",
					labels: [],
					effort: "e2e-alpha",
					phase: "",
					record_type: "score:idea",
				},
			},
		}),
	);
	await page.goto("/#/backlog/e2e-alpha/rec-idea");
	const list = page.locator('[data-linked-artifacts="idea"]');
	await list.getByRole("link", { name: "Plan update" }).click();
	await expect(page).toHaveURL(/#\/artifacts\/plan\.v1$/);
});

test("an effort page lists linked artifacts and opens the latest revision", async ({
	page,
}) => {
	await stubLibrary(page);
	await page.goto("/#/effort/e2e-alpha");
	const list = page.locator('[data-linked-artifacts="effort"]');
	await expect(list.getByRole("link")).toHaveCount(1);
	await list.getByRole("link", { name: "Plan update" }).click();
	await expect(page).toHaveURL(/#\/artifacts\/plan\.v1$/);
});

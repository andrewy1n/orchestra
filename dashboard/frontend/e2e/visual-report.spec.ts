import { expect, test } from "@playwright/test";
import type { ArtifactHistoryRevision } from "../src/api-types.js";

const SUBJECT = "e2e-phase-visual-report";

test("opens the seeded visual report and plays the video", async ({ page }) => {
	const response = await page.request.get("/api/artifacts/history", {
		params: { subject: SUBJECT },
	});
	await expect(response).toBeOK();
	const history: ArtifactHistoryRevision[] = await response.json();
	expect(history).toHaveLength(1);
	const revision = history[0].summary.id;
	await page.goto(`/#/artifacts/${SUBJECT}/${revision}`);
	await expect(
		page.getByRole("heading", { name: history[0].summary.title }),
	).toBeVisible();
	const frame = page.frameLocator("iframe");
	const images = frame.locator("img");
	await expect(images.first()).toBeVisible();
	await expect
		.poll(() =>
			images.first().evaluate((image: HTMLImageElement) => image.naturalWidth),
		)
		.toBeGreaterThan(0);
	const video = frame.locator("video");
	await expect(video).toBeVisible();
	await video.evaluate(async (element: HTMLVideoElement) => {
		element.muted = true;
		await element.play();
	});
	await expect
		.poll(() =>
			video.evaluate((element: HTMLVideoElement) => element.currentTime),
		)
		.toBeGreaterThan(0);
});

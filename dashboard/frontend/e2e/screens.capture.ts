/// <reference lib="dom" />
import { execFileSync } from "node:child_process";
import { rename, stat, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { expect, test } from "@playwright/test";
import type { ArtifactHistoryRevision } from "../src/api-types.js";
import { openTab, phaseUrl, waitForPullRequests } from "./blueprint-support.ts";

const output = resolve(import.meta.dirname, "../../../.suite/capture");

test("capture the seeded dashboard", async ({ browser, request }, info) => {
	const revision = execFileSync("git", ["rev-parse", "HEAD"], {
		encoding: "utf8",
	}).trim();
	const history = await request.get("/api/artifacts/history", {
		params: { subject: "history-live" },
	});
	await expect(history).toBeOK();
	const revisions: ArtifactHistoryRevision[] = await history.json();
	expect(revisions).toHaveLength(1);
	await waitForPullRequests(request);

	const images: string[] = [];
	const video = "walkthrough.webm";
	for (const width of [390, 1280]) {
		const context = await browser.newContext({
			baseURL: info.project.use.baseURL,
			storageState: info.project.use.storageState,
			viewport: { width, height: 900 },
			reducedMotion: "reduce",
			recordVideo:
				width === 1280 ? { dir: info.outputPath("video") } : undefined,
		});
		const page = await context.newPage();
		const recording = page.video();
		const capture = async (screen: string): Promise<void> => {
			await page.waitForLoadState("networkidle");
			await page.evaluate(() => document.fonts.ready.then(() => undefined));
			const name = `${screen}-${width}.png`;
			await page.screenshot({
				path: join(output, name),
				animations: "disabled",
			});
			images.push(name);
		};
		try {
			for (const [screen, route, ready] of [
				["home", "/#/", "main [data-hub]"],
				["areas", "/#/areas", "main [data-product-index]"],
				["area", "/#/area/e2e-area", "[data-area-screen]"],
				["effort", "/#/effort/e2e-bp", "[data-effort-title]"],
				["milestone", "/#/milestone/e2e-bp/bp-m1", "[data-milestone-title]"],
				["ideas", "/#/ideas", '[data-open-idea="work-walkthrough"]'],
				[
					"artifact-gallery",
					"/#/artifacts",
					'main a:has-text("gallery-live draft")',
				],
				[
					"artifact-revision",
					`/#/artifacts/history-live/${revisions[0].summary.id}`,
					'main h1:has-text("history-live draft")',
				],
			]) {
				await page.goto(route);
				await expect(page.locator(ready)).toBeVisible();
				await capture(screen);
			}
			await page.goto(phaseUrl("bp-draft"));
			await expect(page.locator("[data-phase-title]")).toBeVisible();
			for (const tab of ["contract", "plan", "build", "proof"]) {
				await openTab(page, tab);
				await capture(`phase-${tab}`);
			}
		} finally {
			await context.close();
		}
		if (recording) await rename(await recording.path(), join(output, video));
	}
	for (const name of [...images, video]) {
		expect((await stat(join(output, name))).size, name).toBeGreaterThan(0);
	}
	const pending = join(output, "manifest.tmp");
	await writeFile(pending, JSON.stringify({ revision, images, video }));
	await rename(pending, join(output, "manifest.json"));
});

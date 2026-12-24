/// <reference lib="dom" />
import { execFileSync } from "node:child_process";
import { rename, stat, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { expect, type Page, test } from "@playwright/test";
import type { ArtifactHistoryRevision } from "../src/api-types.js";
import { openTab, phaseUrl, waitForPullRequests } from "./blueprint-support.ts";

import { recordWalkthrough, walkthroughViewport } from "./walkthrough.ts";

const output = resolve(import.meta.dirname, "../../../.suite/capture");

async function settle(page: Page): Promise<void> {
	await page.waitForLoadState("networkidle");
	await page.evaluate(async () => {
		await document.fonts.ready;
		for (let top = 0; top < document.body.scrollHeight; top += innerHeight) {
			scrollTo(0, top);
			await new Promise((done) => setTimeout(done, 50));
		}
		scrollTo(0, 0);
	});
	await expect
		.poll(
			() =>
				page.evaluate(() =>
					[...document.querySelectorAll("body *")]
						.filter((element) => {
							const box = element.getBoundingClientRect();
							const text = [...element.childNodes]
								.filter((node) => node.nodeType === Node.TEXT_NODE)
								.map((node) => node.textContent)
								.join("")
								.trim();
							return (
								(text.startsWith("Loading") ||
									element.matches("code.language-mermaid")) &&
								element.checkVisibility() &&
								box.height > 0
							);
						})
						.map((element) => element.textContent),
				),
			{ timeout: 15_000 },
		)
		.toEqual([]);
}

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
	const compared = await request.get("/api/artifacts/history", {
		params: { subject: "fixture-md" },
	});
	await expect(compared).toBeOK();
	const versions: ArtifactHistoryRevision[] = await compared.json();
	expect(versions).toHaveLength(2);
	await waitForPullRequests(request);

	const images: string[] = [];
	const video = "walkthrough.webm";
	const options = {
		baseURL: info.project.use.baseURL,
		storageState: info.project.use.storageState,
		timezoneId: info.project.use.timezoneId,
		locale: info.project.use.locale,
	};
	for (const width of [390, walkthroughViewport.width]) {
		const context = await browser.newContext({
			...options,
			viewport: { width, height: 900 },
			reducedMotion: "reduce",
		});
		const page = await context.newPage();
		await page.clock.setFixedTime("2026-01-05T12:30:00Z");
		const capture = async (screen: string): Promise<void> => {
			await page.setViewportSize({ width, height: 900 });
			await settle(page);
			const hidden = await page.evaluate(() =>
				Math.max(
					0,
					...[...document.querySelectorAll("body *")]
						.filter(
							(element) =>
								/auto|scroll/.test(getComputedStyle(element).overflowY) &&
								element.clientWidth > innerWidth / 2,
						)
						.map((element) => element.scrollHeight - element.clientHeight),
				),
			);
			if (hidden > 0) {
				await page.setViewportSize({ width, height: 900 + hidden });
				await settle(page);
			}
			const name = `${screen}-${width}.png`;
			const shot = { animations: "disabled", fullPage: true } as const;
			let previous: Buffer | undefined;
			let current = await page.screenshot(shot);
			await expect(async () => {
				previous = current;
				current = await page.screenshot(shot);
				expect(current.equals(previous)).toBe(true);
			}).toPass({ intervals: [250], timeout: 15_000 });
			await writeFile(join(output, name), current);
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
				["journal", "/#/journal/e2e-alpha", "[data-journal-screen]"],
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
				[
					"artifact-compare",
					`/#/artifacts/fixture-md/compare/${versions[1].summary.id}/${versions[0].summary.id}`,
					'main h1:has-text("Compare r1 with r2")',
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
			await page.goto(phaseUrl("bp-done"));
			await expect(page.locator("[data-phase-outcome]")).toBeVisible();
			await capture("phase-done");
			await page.goto("/#/ideas");
			await page.locator("a.idea-title").first().click();
			await expect(page.locator('[data-detail="backlog"]')).toBeVisible();
			await capture("idea-detail");
		} finally {
			await context.close();
		}
	}
	const chapters = await recordWalkthrough(
		browser,
		options,
		info.outputPath("video"),
		join(output, video),
	);
	expect(chapters.map(({ screen }) => `${screen}-390.png`).sort()).toEqual(
		images.filter((name) => name.endsWith("-390.png")).sort(),
	);
	for (const name of [...images, video]) {
		expect((await stat(join(output, name))).size, name).toBeGreaterThan(0);
	}
	const pending = join(output, "manifest.tmp");
	await writeFile(
		pending,
		JSON.stringify({ revision, images, video, chapters }),
	);
	await rename(pending, join(output, "manifest.json"));
});

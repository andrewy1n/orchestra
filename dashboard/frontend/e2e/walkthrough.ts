/// <reference lib="dom" />
import { performance } from "node:perf_hooks";
import {
	type Browser,
	type BrowserContextOptions,
	expect,
	type Page,
} from "@playwright/test";

export const walkthroughViewport = { width: 1280, height: 900 };

interface Chapter {
	screen: string;
	start: number;
}

async function drawPointer(page: Page): Promise<void> {
	await page.addInitScript(() => {
		const pointer = document.createElement("div");
		pointer.style.cssText =
			"position:fixed;left:50%;top:50%;width:22px;height:22px;z-index:2147483647;" +
			"border:3px solid white;border-radius:50%;background:#2563eb;" +
			"box-shadow:0 0 0 2px #172554;pointer-events:none;translate:-50% -50%";
		document.addEventListener("DOMContentLoaded", () => {
			document.documentElement.append(pointer);
		});
		document.addEventListener(
			"pointermove",
			(event) => {
				pointer.style.left = `${event.clientX}px`;
				pointer.style.top = `${event.clientY}px`;
			},
			true,
		);
	});
}

export async function recordWalkthrough(
	browser: Browser,
	options: BrowserContextOptions,
	videoDir: string,
	destination: string,
): Promise<Chapter[]> {
	const context = await browser.newContext({
		...options,
		viewport: walkthroughViewport,
		reducedMotion: "no-preference",
		recordVideo: { dir: videoDir, size: walkthroughViewport },
	});
	const chapters: Chapter[] = [];
	const started = performance.now();
	const page = await context.newPage();
	try {
		await drawPointer(page);
		await page.clock.setFixedTime("2026-01-05T12:30:00Z");
		const click = (selector: string) =>
			page.locator(selector).first().click({ timeout: 4_000 });
		const chapter = async (screen: string, ready: string): Promise<void> => {
			await expect(page.locator(ready).first()).toBeVisible({ timeout: 4_000 });
			await page.evaluate(async () => {
				await document.fonts.ready;
			});
			chapters.push({ screen, start: (performance.now() - started) / 1000 });
			// Hold the settled screen so it can be read in the recording.
			await page.waitForTimeout(1750);
		};

		await page.goto("/#/journal/e2e-alpha", { timeout: 4_000 });
		await chapter("journal", "[data-journal-screen]");
		await click('[data-tab="work"]');
		await chapter("home", "main [data-hub]");
		await click('[data-tab="product"]');
		await chapter("areas", "main [data-product-index]");
		await click('main [data-area-choice="e2e-area"]');
		await chapter("area", "[data-area-screen]");
		await click('[data-tab="product"]');
		await click('main a[href="#/areas/unassigned"]');
		await click('[data-effort-row="e2e-bp"]');
		await chapter("effort", "[data-effort-title]");
		await click(
			'[data-side-needs] [data-needs="draft-pr-blockers:bp-draft"] a',
		);
		for (const tab of ["contract", "plan", "build", "proof"]) {
			await click(`[data-phase-tab="${tab}"]`);
			await chapter(`phase-${tab}`, `[data-phase-panel="${tab}"]`);
		}
		await click('[data-breadcrumb] a[href="#/effort/e2e-bp"]');
		await click('[data-act="show-finished-milestones"]');
		await click('[data-milestone-link="bp-m1"]');
		await chapter("milestone", "[data-milestone-title]");
		await click('[data-phase-row="bp-done"]');
		await chapter("phase-done", "[data-phase-outcome]");

		await click('[data-tab="ideas"]');
		await chapter("ideas", '[data-open-idea="work-walkthrough"]');
		await click("a.idea-title");
		await chapter("idea-detail", '[data-detail="backlog"]');
		await click('[data-act="close-detail"]');
		await click('[data-tab="artifacts"]');
		await chapter("artifact-gallery", 'main a:has-text("gallery-live draft")');
		await click('main a[href="#/artifacts/history-live"]');
		await chapter(
			"artifact-revision",
			'main h1:has-text("history-live draft")',
		);
		await click('[data-tab="artifacts"]');
		await click('main a[href="#/artifacts/fixture-md"]');
		await click('main a[title="Compare r1 with r2"]');
		await chapter("artifact-compare", 'main h1:has-text("Compare r1 with r2")');
		expect(
			performance.now() - started,
			"walkthrough duration in ms",
		).toBeLessThan(44_000);
	} finally {
		await context.close();
	}
	const recording = page.video();
	if (recording === null) throw new Error("walkthrough recording is missing");
	await recording.saveAs(destination);
	return chapters;
}

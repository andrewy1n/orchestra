/// <reference lib="dom" />
import { performance } from "node:perf_hooks";
import {
	type Browser,
	type BrowserContextOptions,
	expect,
	type Page,
} from "@playwright/test";

import { assertWalkthroughWithinLimit } from "../src/testing/walkthroughLimit.ts";
import {
	LIVE_SCREENS,
	phaseUrl,
	REVIEW_PHASE,
	REVIEW_STATES,
	setLive,
} from "./blueprint-support.ts";

export const walkthroughViewport = { width: 1280, height: 900 };

interface Chapter {
	screen: string;
	start: number;
}

export async function waitForLoaded(page: Page): Promise<void> {
	await page.evaluate(async () => {
		await document.fonts.ready;
	});
	await expect
		.poll(
			() =>
				page.evaluate(() =>
					[...document.querySelectorAll("body *")]
						.filter((element) => {
							const text = [...element.childNodes]
								.filter((node) => node.nodeType === Node.TEXT_NODE)
								.map((node) => node.textContent)
								.join("")
								.trim();
							return (
								(text.startsWith("Loading") ||
									element.matches("code.language-mermaid")) &&
								element.checkVisibility() &&
								element.getBoundingClientRect().height > 0
							);
						})
						.map((element) => element.textContent),
				),
			{ timeout: 15_000 },
		)
		.toEqual([]);
}

async function drawPointer(page: Page): Promise<void> {
	await page.addInitScript(() => {
		if (window.top !== window) return;
		const pointer = document.createElement("div");
		pointer.style.cssText =
			"position:fixed;left:50%;top:50%;width:22px;height:22px;z-index:2147483647;" +
			"border:3px solid white;border-radius:50%;background:#2563eb;" +
			"box-shadow:0 0 0 2px #172554;pointer-events:none;translate:-50% -50%";
		document.addEventListener("DOMContentLoaded", () => {
			document.documentElement.append(pointer);
			// The recorder can drop the last frame of a page that stops painting.
			pointer.animate([{ opacity: 1 }, { opacity: 0.8 }], {
				duration: 600,
				direction: "alternate",
				iterations: Number.POSITIVE_INFINITY,
			});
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
		const openSection = async (tab: string): Promise<void> => {
			await click(`[data-tab="${tab}"]`);
			await page.mouse.move(
				walkthroughViewport.width / 2,
				walkthroughViewport.height / 2,
			);
		};
		const chapter = async (screen: string, ready: string): Promise<void> => {
			await expect(page.locator(ready).first()).toBeVisible({ timeout: 4_000 });
			await waitForLoaded(page);
			chapters.push({ screen, start: (performance.now() - started) / 1000 });
			// Hold the settled screen so it can be read in the recording.
			await page.waitForTimeout(1500);
		};

		await page.goto("/#/", { timeout: 4_000 });
		await chapter("home", "main [data-hub]");
		await page.locator('[data-panel="planned"]').scrollIntoViewIfNeeded();
		await page.waitForTimeout(1500);
		await openSection("runs");
		await chapter("runs", "[data-run-card]");
		await openSection("shipped");
		await chapter("shipped", "[data-shipped-phase]");
		await openSection("product");
		await chapter("areas", "main [data-product-index]");
		await click('main [data-area-choice="e2e-area"]');
		await chapter("area", "[data-area-screen]");
		await openSection("product");
		await click('main a[href="#/areas/unassigned"]');
		await click('[data-effort-row="e2e-bp"]');
		await chapter("effort", "[data-effort-title]");
		await click(
			'[data-side-needs] [data-needs="draft-pr-blockers:bp-draft"] a',
		);
		for (const tab of ["contract", "plan", "build", "review"]) {
			await click(`[data-phase-tab="${tab}"]`);
			await chapter(`phase-${tab}`, `[data-phase-panel="${tab}"]`);
		}
		try {
			for (const state of REVIEW_STATES) {
				await page.request.post(`/__e2e__/review/${REVIEW_PHASE}`, {
					params: { state },
				});
				await page.goto(`${phaseUrl(REVIEW_PHASE)}/tab/review`, {
					timeout: 4_000,
				});
				await page.reload({ timeout: 4_000 });
				await chapter(
					`phase-review-${state}`,
					state === "merged" ? "[data-merged-graph] svg" : "[data-review-ci]",
				);
				if (state === "noui") {
					await page
						.locator("[data-demo-rail]")
						.getByRole("button", { name: /Updater report/ })
						.click({ timeout: 4_000 });
					await expect(
						page.locator("[data-review-demos] iframe").last(),
					).toBeVisible({ timeout: 4_000 });
					await page
						.locator("[data-gate-receipt] > summary")
						.click({ timeout: 4_000 });
					await chapter("phase-review-demo-html", "[data-review-demos] iframe");
				}
			}
		} finally {
			await page.request.post(`/__e2e__/review/${REVIEW_PHASE}`, {
				params: { state: "default" },
			});
		}
		try {
			for (const [screen, mode, route, ready] of LIVE_SCREENS) {
				await setLive(page.request, mode);
				await page.goto(route, { timeout: 4_000 });
				await page.reload({ timeout: 4_000 });
				await chapter(screen, ready);
			}
			await click('[data-step="review"]');
			await chapter("phase-live-step", "[data-step-dialog]");
			await page.keyboard.press("Escape");
		} finally {
			await setLive(page.request);
		}
		await click('[data-breadcrumb] a[href="#/effort/e2e-bp"]');
		await click('[data-milestone-link="bp-m1"]');
		await chapter("milestone", "[data-milestone-title]");
		await click('[data-phase-row="bp-done"]');
		await chapter("phase-done", "[data-phase-outcome]");
		await openSection("work");
		const branch = page.locator('[data-phase-branch="phase/bp-build"]');
		await expect(branch).toBeVisible({ timeout: 4_000 });
		await branch.scrollIntoViewIfNeeded();
		await branch.click({ timeout: 4_000 });
		await chapter("work-environment", "[data-peek] [data-view-environment]");
		await page.goto(`${phaseUrl("bp-build")}/tab/build`, { timeout: 4_000 });
		const environment = page.locator("[data-phase-environment]");
		await expect(environment).toBeVisible({ timeout: 4_000 });
		if ((await environment.getAttribute("open")) === null) {
			await environment.locator("summary").click({ timeout: 4_000 });
		}
		await expect(environment).toHaveAttribute("open", "");
		await environment.scrollIntoViewIfNeeded();
		await environment.focus();
		await chapter(
			"phase-environment",
			"[data-phase-environment][open] .env-facts",
		);
		await page.goto(`${phaseUrl("bp-build")}/tab/review`, { timeout: 4_000 });
		const launch = page.locator("[data-review-launch]");
		await expect(launch).toBeVisible({ timeout: 4_000 });
		await launch.scrollIntoViewIfNeeded();
		await chapter("phase-review-launch", "[data-review-launch]");

		await openSection("ideas");
		await chapter("ideas", '[data-item-row="work-walkthrough"]');
		await click('[data-item-row="work-walkthrough"] a.title');
		await chapter("idea-detail", "[data-idea-page]");
		await openSection("ideas");
		await click("[data-new-idea]");
		await chapter("idea-form", "[data-new-idea-form]");
		await page.keyboard.press("Escape");
		await page.goto(
			"/#/ideas/record-which-host-and-session-wrote-each-record",
			{
				timeout: 4_000,
			},
		);
		await click("[data-edit-idea]");
		await chapter("idea-edit", "[data-save-idea]");
		await openSection("repairs");
		await chapter("repairs", "[data-repairs-index] .surface");
		await click('main a[href="#/repairs/walkthrough-limit"]');
		await chapter("repair", "[data-repair-page] .surface");
		await openSection("artifacts");
		await chapter("artifact-gallery", 'main a:has-text("gallery-live draft")');
		await click('main a[href="#/artifacts/history-live"]');
		await chapter(
			"artifact-revision",
			'main h1:has-text("history-live draft")',
		);
		await openSection("artifacts");
		await click('main a[href="#/artifacts/fixture-md"]');
		await click('main a[title="Compare r1 with r2"]');
		await chapter("artifact-compare", 'main h1:has-text("Compare r1 with r2")');
		assertWalkthroughWithinLimit(performance.now() - started);
	} finally {
		await context.close();
	}
	const recording = page.video();
	if (recording === null) throw new Error("walkthrough recording is missing");
	await recording.saveAs(destination);
	return chapters;
}

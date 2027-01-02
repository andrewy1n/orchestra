/// <reference lib="dom" />
import { execFileSync } from "node:child_process";
import { rename, stat, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { expect, type Page, test } from "@playwright/test";
import type { ArtifactHistoryRevision } from "../src/api-types.js";
import {
	LIVE_SCREENS,
	openTab,
	phaseUrl,
	REVIEW_PHASE,
	REVIEW_STATES,
	setLive,
	setReviewState,
	waitForPullRequests,
} from "./blueprint-support.ts";
import { waitForAll } from "./loaded.ts";
import {
	recordWalkthrough,
	waitForLoaded,
	walkthroughViewport,
} from "./walkthrough.ts";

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
	await waitForLoaded(page);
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
		const capture = async (
			screen: string,
			options: { fullPage?: boolean } = {},
		): Promise<void> => {
			const fullPage = options.fullPage ?? true;
			if (fullPage) {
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
			} else {
				await waitForLoaded(page);
			}
			const name = `${screen}-${width}.png`;
			const shot = { animations: "disabled", fullPage } as const;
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
				["runs", "/#/runs", "[data-run-card]"],
				["shipped", "/#/shipped", '[data-shipped-phase="bp-merged"]'],
				["areas", "/#/areas", "main [data-product-index]"],
				["area", "/#/area/e2e-area", "[data-area-screen]"],
				["effort", "/#/effort/e2e-bp", "[data-effort-title]"],
				["milestone", "/#/milestone/e2e-bp/bp-m1", "[data-milestone-title]"],
				["ideas", "/#/ideas", '[data-item-row="work-walkthrough"]'],
				[
					"repairs",
					"/#/repairs",
					'[data-repairs-index] section[aria-label="Needs you"] .surface',
				],
				["repair", "/#/repairs/walkthrough-limit", "[data-repair-page] .term"],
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
				await waitForAll(page);
				await expect(page.locator(ready)).toBeVisible();
				await capture(screen);
			}
			await page.goto(phaseUrl("bp-draft"));
			await waitForAll(page);
			await expect(page.locator("[data-phase-title]")).toBeVisible();
			for (const tab of ["contract", "plan", "build", "review"]) {
				await openTab(page, tab);
				await capture(`phase-${tab}`);
			}
			await page.goto("/#/");
			await waitForAll(page);
			await expect(page.locator("[data-hub]")).toBeVisible();
			await page.setViewportSize({ width, height: 900 });
			await settle(page);
			const branch = page.locator('[data-phase-branch="phase/bp-build"]');
			await expect(branch).toBeVisible();
			await branch.scrollIntoViewIfNeeded();
			await branch.click();
			const peek = page
				.locator("[data-peek]")
				.filter({ hasText: "Phase environment" });
			await expect(peek).toBeVisible();
			await expect(
				peek.getByRole("link", { name: "View environment" }),
			).toBeVisible();
			await peek.scrollIntoViewIfNeeded();
			await expect(peek).toBeVisible();
			await capture("work-environment", { fullPage: false });
			await page.goto(`${phaseUrl("bp-build")}/tab/build`);
			await waitForAll(page);
			const environment = page.locator("[data-phase-environment]");
			await expect(environment).toBeVisible();
			await page.setViewportSize({ width, height: 900 });
			await settle(page);
			if ((await environment.getAttribute("open")) === null) {
				await environment.locator("summary").click();
			}
			await expect(environment).toHaveAttribute("open", "");
			await expect(environment.locator(".env-facts").first()).toBeVisible();
			await environment.scrollIntoViewIfNeeded();
			await environment.focus();
			await expect(environment).toBeFocused();
			await capture("phase-environment", { fullPage: false });
			await page.goto(`${phaseUrl("bp-build")}/tab/review`);
			await waitForAll(page);
			const launch = page.locator("[data-review-launch]");
			await expect(launch).toBeVisible();
			await page.setViewportSize({ width, height: 900 });
			await settle(page);
			await launch.scrollIntoViewIfNeeded();
			await expect(launch).toBeVisible();
			await capture("phase-review-launch", { fullPage: false });
			for (const state of REVIEW_STATES) {
				await setReviewState(request, state);
				await page.goto(`${phaseUrl(REVIEW_PHASE)}/tab/review`);
				await page.reload();
				await waitForAll(page);
				await expect(
					page
						.locator(
							state === "merged"
								? "[data-merged-graph] svg"
								: "[data-review-ci]",
						)
						.first(),
				).toBeVisible();
				if (state === "noui" || state === "single-demo") {
					await expect(page.locator("[data-review-demos]")).toBeVisible();
					await expect(page.locator("[data-gate-receipt]")).not.toHaveAttribute(
						"open",
						"",
					);
				}
				await capture(`phase-review-${state}`);
				if (state === "noui") {
					await page
						.locator("[data-demo-rail]")
						.getByRole("button", { name: /Updater report/ })
						.click();
					await expect(
						page.locator("[data-review-demos] iframe").last(),
					).toBeVisible();
					await page.locator("[data-gate-receipt] > summary").click();
					await capture("phase-review-demo-html");
				}
			}
			await setReviewState(request, "default");
			for (const [screen, mode, route, ready] of LIVE_SCREENS) {
				await setLive(request, mode);
				await page.goto(route);
				await page.reload();
				await waitForAll(page);
				await expect(page.locator(ready).first()).toBeVisible();
				await capture(screen);
			}
			await page.setViewportSize({ width, height: 900 });
			await settle(page);
			await page.locator('[data-step="review"]').first().click();
			await expect(page.locator("[data-step-dialog]")).toBeVisible();
			await capture("phase-live-step", { fullPage: false });
			await setLive(request);
			await page.goto(phaseUrl("bp-done"));
			await waitForAll(page);
			await expect(page.locator("[data-phase-outcome]")).toBeVisible();
			await capture("phase-done");
			await page.goto("/#/ideas");
			await waitForAll(page);
			await page.locator('[data-item-row="work-walkthrough"] a.title').click();
			await expect(page.locator("[data-idea-page]")).toBeVisible();
			await capture("idea-detail");
			await page.goto("/#/ideas");
			await waitForAll(page);
			await page.getByRole("button", { name: "New idea" }).click();
			await expect(page.locator("[data-new-idea-form]")).toBeVisible();
			await capture("idea-form");
			await page.keyboard.press("Escape");
			await page.goto(
				"/#/ideas/record-which-host-and-session-wrote-each-record",
			);
			await waitForAll(page);
			await page.locator("[data-edit-idea]").click();
			await expect(page.locator("[data-save-idea]")).toBeVisible();
			await capture("idea-edit");
		} finally {
			await setLive(request);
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

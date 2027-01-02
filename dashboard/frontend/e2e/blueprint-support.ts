import { type APIRequestContext, expect, type Page } from "@playwright/test";
import { waitForPage } from "./loaded.ts";

export const EFFORT = "e2e-bp";
export const CSP =
	"sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; media-src data:";

export type Theme = "light" | "dark";

export const REVIEW_PHASE = "bp-build";
export const LIVE_PHASE = "bp-build";
export const REVIEW_STATES = [
	"ready",
	"running",
	"auto",
	"blocked",
	"merged",
	"noui",
	"single-demo",
	"tour",
] as const;
export type ReviewState =
	| (typeof REVIEW_STATES)[number]
	| "tour-unavailable"
	| "refused"
	| "unchecked"
	| "default";

export async function setReviewState(
	request: APIRequestContext,
	state: ReviewState,
): Promise<void> {
	const response = await request.post(`/__e2e__/review/${REVIEW_PHASE}`, {
		params: { state },
	});
	await expect(response).toBeOK();
}

export function phaseUrl(phase: string): string {
	return `/#/phase/${EFFORT}/${phase}`;
}

export async function useTheme(page: Page, theme: Theme): Promise<void> {
	await page.addInitScript((value) => {
		window.localStorage.setItem("theme", value);
	}, theme);
}

interface PullRequestProbe {
	progress: { pull_request: { state: string } | null } | null;
}

export async function waitForPullRequests(
	request: APIRequestContext,
): Promise<void> {
	for (const [phase, state] of [
		["bp-draft", "draft"],
		["bp-merged", "merged"],
	] as const) {
		await expect
			.poll(
				async () => {
					const response = await request.get("/api/phase", {
						params: { effort: EFFORT, phase },
					});
					const body: PullRequestProbe = await response.json();
					return body.progress?.pull_request?.state ?? null;
				},
				{ timeout: 30_000 },
			)
			.toBe(state);
	}
}

export async function openPhase(
	page: Page,
	request: APIRequestContext,
	phase: string,
): Promise<void> {
	await waitForPullRequests(request);
	await page.goto(phaseUrl(phase));
	await waitForPage(page, "phase");
	await expect(page.locator("[data-phase-title]")).toBeVisible();
}

export async function openTab(page: Page, tab: string): Promise<void> {
	await page.locator(`[data-phase-tab="${tab}"]`).click();
	await expect(page.locator(`[data-phase-panel="${tab}"]`)).toBeVisible();
}

export async function expectNoHorizontalScroll(page: Page): Promise<void> {
	const sizes = await page.evaluate(() => ({
		scroll: document.documentElement.scrollWidth,
		client: document.documentElement.clientWidth,
	}));
	expect(sizes.scroll).toBeLessThanOrEqual(sizes.client);
}

export type LiveMode = "agent" | "checks";

export async function setLive(
	request: APIRequestContext,
	mode?: LiveMode,
): Promise<void> {
	const response = await request.post(`/__e2e__/live/${LIVE_PHASE}`, {
		params: mode ? { mode } : {},
	});
	await expect(response).toBeOK();
}

/** The live screens, with the run that each one needs and the part that shows it. */
export const LIVE_SCREENS: readonly (readonly [
	string,
	LiveMode,
	string,
	string,
])[] = [
	["home-live", "agent", "/#/", "[data-live-line]"],
	["runs-live", "agent", "/#/runs", "[data-live-line]"],
	[
		"phase-live-agent",
		"agent",
		`${phaseUrl(LIVE_PHASE)}/tab/build`,
		"[data-live-step]",
	],
	[
		"phase-live-checks",
		"checks",
		`${phaseUrl(LIVE_PHASE)}/tab/build`,
		'[data-check-output="test-shop"]',
	],
];

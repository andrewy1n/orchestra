/// <reference lib="dom" />
import { expect, type Page, test } from "@playwright/test";
import {
	EFFORT,
	expectNoHorizontalScroll,
	openTab,
	phaseUrl,
	useTheme,
} from "./blueprint-support.ts";

const BUILD = "bp-build";
const SIBLING = "bp-merged";

async function environments(page: Page) {
	return page.evaluate(async () => {
		const response = await fetch("/api/environments", {
			headers: { accept: "application/json" },
		});
		return {
			status: response.status,
			body: await response.json(),
		};
	});
}

async function phaseRow(page: Page, phase: string) {
	const listed = await environments(page);
	expect(listed.status).toBe(200);
	const row = listed.body.environments.find(
		(item: { kind: string; phase: string }) =>
			item.kind === "phase" && item.phase === phase,
	);
	expect(row, phase).toBeTruthy();
	return row as {
		id: string;
		preview_url?: string;
		state: string;
		worktree: string;
		branch: string;
		reason: string;
		owner_class: string;
	};
}

async function stopPhase(page: Page, phase: string) {
	let listed: Awaited<ReturnType<typeof environments>>;
	try {
		listed = await environments(page);
	} catch {
		return;
	}
	const row = listed.body.environments.find(
		(item: { kind: string; phase: string }) =>
			item.kind === "phase" && item.phase === phase,
	);
	if (!row?.actions?.includes("stop")) return;
	await page.evaluate(
		async ({ id, generation, policy }) => {
			await fetch(`/api/environments/${id}/actions`, {
				method: "POST",
				headers: {
					"content-type": "application/json",
					accept: "application/json",
				},
				body: JSON.stringify({
					action: "stop",
					generation,
					policy_revision: policy,
					confirm: true,
				}),
			});
		},
		{
			id: row.id,
			generation: row.generation,
			policy: listed.body.policy_revision,
		},
	);
}

test.afterEach(async ({ page }) => {
	await page.unrouteAll({ behavior: "ignoreErrors" });
	if (page.url() === "about:blank") {
		await page.goto("/#/");
	}
	await stopPhase(page, BUILD);
	await stopPhase(page, SIBLING);
	await page.request.post(`/__e2e__/environment-setup/${BUILD}`, {
		params: { fail: "0" },
	});
});

test("R4 Work identifies the phase branch and opens the matching environment", async ({
	page,
}) => {
	await page.goto("/#/");
	const branch = page.locator("[data-phase-branch]").first();
	await expect(branch).toBeVisible();
	await branch.hover();
	const peek = page
		.locator("[data-peek]")
		.filter({ hasText: "Phase environment" });
	await expect(peek).toBeVisible();
	await expect(peek.getByText("View environment")).toBeVisible();
	await peek.getByRole("button", { name: "Copy Branch" }).click();
	await peek.getByRole("link", { name: "View environment" }).click();
	await expect(page.locator("[data-phase-environment]")).toBeVisible();
	await expect(page.locator("[data-phase-environment]")).toBeFocused();
});

test("environment facts keep one label and copy beside the value", async ({
	page,
}) => {
	await page.goto(`${phaseUrl(BUILD)}/tab/build`);
	const panel = page.locator("[data-phase-environment]");
	await expect(panel).toBeVisible();
	await expect(panel.locator("summary .env-chevron")).toBeVisible();
	const factLabels = await panel.locator(".env-facts dt").allTextContents();
	expect(factLabels.length).toBeGreaterThan(0);
	expect(new Set(factLabels).size).toBe(factLabels.length);
	await expect(panel.locator(".env-facts .peek-label")).toHaveCount(0);
	const copyGap = await panel
		.locator(".env-copy")
		.first()
		.evaluate((copy) => {
			const code = copy.querySelector("code");
			const button = copy.querySelector("button");
			if (!code || !button) return Number.POSITIVE_INFINITY;
			return (
				button.getBoundingClientRect().left - code.getBoundingClientRect().right
			);
		});
	expect(copyGap).toBeGreaterThanOrEqual(0);
	expect(copyGap).toBeLessThan(24);
	const copyAlign = async (root: ReturnType<Page["locator"]>) =>
		root.locator(".env-copy").evaluateAll((copies) =>
			copies.map((copy) => {
				const code = copy.querySelector("code");
				const glyph = copy.querySelector("button svg");
				if (!code || !glyph) return Number.POSITIVE_INFINITY;
				const codeBox = code.getBoundingClientRect();
				const glyphBox = glyph.getBoundingClientRect();
				const line = Math.min(codeBox.height, 18);
				return Math.abs(
					glyphBox.top + glyphBox.height / 2 - (codeBox.top + line / 2),
				);
			}),
		);
	expect(Math.max(...(await copyAlign(panel)))).toBeLessThan(2);

	await page.goto("/#/");
	const branch = page.locator("[data-phase-branch]").first();
	await branch.hover();
	const peek = page
		.locator("[data-peek]")
		.filter({ hasText: "Phase environment" });
	await expect(peek).toBeVisible();
	const peekLabels = await peek.locator(".env-facts dt").allTextContents();
	expect(peekLabels).toEqual(["Branch", "Worktree"]);
	await expect(peek.locator(".peek-label")).toHaveCount(0);
	await expect(peek.locator("[data-view-environment] svg")).toBeVisible();
	expect(Math.max(...(await copyAlign(peek)))).toBeLessThan(2);
});

test("R4 task segments and the inspector show task environment details", async ({
	page,
	request,
}) => {
	await page.goto(phaseUrl(BUILD));
	await expect(page.locator("[data-phase-title]")).toBeVisible();
	await openTab(page, "build");
	await expect(page.locator("[data-build-graph-split]")).toBeVisible();
	await expect(page.locator("[data-phase-environment]")).toBeVisible();
	const node = page
		.locator("[data-graph-node], [data-inspector-target]")
		.first();
	await node.click();
	await expect(page.locator("[data-build-drawer]")).toBeVisible();
	await expect(
		page.locator("[data-build-drawer] [role=tab]").allTextContents(),
	).resolves.toEqual(["Summary", "Environment", "Attempts (0)", "Transcript"]);
	await page.locator("#drawer-tab-summary").focus();
	await page.keyboard.press("ArrowRight");
	await expect(page.locator("#drawer-tab-environment")).toHaveAttribute(
		"aria-selected",
		"true",
	);
	await expect(page.locator("[data-task-environment]")).toBeVisible();
	const taskLabels = await page
		.locator("[data-task-environment] .env-facts dt")
		.allTextContents();
	expect(new Set(taskLabels).size).toBe(taskLabels.length);
	await expect(
		page.locator("[data-task-environment] .env-facts .peek-label"),
	).toHaveCount(0);
	await page.keyboard.press("Escape");
	await expect(page.locator("[data-build-drawer]")).toHaveCount(0);
	await expect(node).toBeFocused();
	await request.post(`/__e2e__/environment-setup/${BUILD}`, {
		params: { fail: "0" },
	});
});

test("R5 Review starts the phase app and opens the verified URL", async ({
	page,
	context,
}) => {
	await page.goto(`${phaseUrl(BUILD)}/tab/review`);
	await expect(page.locator("[data-review-launch]")).toBeVisible();
	await page.locator("[data-start-dev-server]").click();
	await expect(page.locator("[data-open-dev-server]")).toBeVisible({
		timeout: 30_000,
	});
	const popupPromise = context.waitForEvent("page");
	await page.locator("[data-open-dev-server]").click();
	const popup = await popupPromise;
	await expect(popup.locator("body")).toContainText(`phase preview ${BUILD}`);
	const preview = await phaseRow(page, BUILD);
	expect(preview.preview_url).toBeTruthy();
	const previewOrigin = new URL(preview.preview_url ?? "").origin;
	const denied = await page.request.post(
		`${preview.preview_url}api/environments/${preview.id}/actions`,
		{
			headers: {
				"content-type": "application/json",
				origin: previewOrigin,
			},
			data: {
				action: "stop",
				generation: "x",
				policy_revision: "x",
				confirm: true,
			},
		},
	);
	expect(denied.status()).toBe(403);
	expect(await denied.text()).toMatch(/environment controls are disabled/i);
	await popup.close();
});

test("R5 Overview can stop and restart without harming a sibling", async ({
	page,
}) => {
	test.setTimeout(60_000);
	await page.goto(`${phaseUrl(BUILD)}/tab/review`);
	await page.locator("[data-start-dev-server]").click();
	await expect(page.locator("[data-open-dev-server]")).toBeVisible({
		timeout: 30_000,
	});
	await page.goto(`${phaseUrl(SIBLING)}/tab/review`);
	await expect(page.locator("[data-review-launch]")).toBeVisible();
	if (await page.locator("[data-start-dev-server]").isVisible()) {
		await page.locator("[data-start-dev-server]").click();
		await expect(page.locator("[data-open-dev-server]")).toBeVisible({
			timeout: 30_000,
		});
	}
	const sibling = await phaseRow(page, SIBLING);
	const siblingUrl = sibling.preview_url ?? "";
	expect(siblingUrl).toBeTruthy();

	await page.goto(`${phaseUrl(BUILD)}/tab/build`);
	await expect(page.locator("[data-phase-environment]")).toBeVisible();
	await page.locator("[data-restart-services]").click();
	await expect(page.locator("[data-environment-health]")).toContainText(
		/healthy/i,
		{ timeout: 30_000 },
	);
	await page.getByRole("button", { name: "Stop services" }).click();
	await expect(page.locator("[data-stop-confirm]")).toContainText(BUILD);
	await page.getByRole("button", { name: "Cancel" }).click();
	await expect(page.locator("[data-stop-confirm]")).toHaveCount(0);
	await page.getByRole("button", { name: "Stop services" }).click();
	await page.locator("[data-stop-services]").click();
	await expect(page.locator("[data-environment-health]")).toContainText(
		/stopped|No services|Services stopped/i,
		{ timeout: 20_000 },
	);

	const still = await page.request.get(siblingUrl);
	expect(still.ok()).toBeTruthy();
	expect(await still.text()).toContain(`phase preview ${SIBLING}`);
});

test("R4 blocked setup is explained and recovery restores inspection", async ({
	page,
	request,
}) => {
	await request.post(`/__e2e__/environment-setup/${BUILD}`, {
		params: { fail: "1" },
	});
	await page.goto(`${phaseUrl(BUILD)}/tab/review`);
	await page.locator("[data-start-dev-server]").click();
	await expect(
		page.locator("[data-review-launch-error], [data-environment-health]"),
	).toBeVisible({
		timeout: 30_000,
	});
	await expect
		.poll(async () => (await phaseRow(page, BUILD)).state)
		.toBe("failed");
	const failed = await phaseRow(page, BUILD);
	expect(failed.reason).toMatch(/API setup failed|database migration/i);
	await page.goto("/#/");
	const card = page
		.locator("[data-phase-card]")
		.filter({ hasText: "Building" });
	await expect(card.locator("[data-blocked]")).toBeVisible();
	await card.locator("[data-blocked]").click();
	await expect(page.locator("[data-peek]")).toContainText(
		/API setup failed|database migration/i,
	);
	await request.post(`/__e2e__/environment-setup/${BUILD}`, {
		params: { fail: "0" },
	});
	await page.goto(`${phaseUrl(BUILD)}/tab/build`);
	await expect(page.locator("[data-phase-environment]")).toBeVisible();
});

test("R6 environments reflow at 320 CSS pixels and work in both themes", async ({
	page,
}) => {
	for (const theme of ["light", "dark"] as const) {
		await useTheme(page, theme);
		await page.setViewportSize({ width: 320, height: 800 });
		await page.goto("/#/");
		await expect(page.locator("[data-phase-branch]").first()).toBeVisible();
		await expectNoHorizontalScroll(page);
		await page.goto(`${phaseUrl(BUILD)}/tab/build`);
		await expect(page.locator("[data-phase-environment]")).toBeVisible();
		await expectNoHorizontalScroll(page);
		await page.goto(`${phaseUrl(BUILD)}/tab/review`);
		await expect(page.locator("[data-review-launch]")).toBeVisible();
		await expectNoHorizontalScroll(page);
	}
});

test("R6 clipboard failure selects the branch text", async ({ page }) => {
	await page.addInitScript(() => {
		Object.defineProperty(navigator, "clipboard", {
			value: {
				writeText: async () => {
					throw new Error("denied");
				},
			},
		});
	});
	await page.goto("/#/");
	const branch = page.locator("[data-phase-branch]").first();
	await branch.click();
	const peek = page
		.locator("[data-peek]")
		.filter({ hasText: "Phase environment" });
	await peek.getByRole("button", { name: "Copy Branch" }).click();
	await expect(peek.getByRole("status")).toContainText("copy command");
});

test("R4 Work still renders when environment listing fails", async ({
	page,
}) => {
	await page.route("**/api/environments", (route) =>
		route.fulfill({
			status: 500,
			contentType: "application/json",
			body: JSON.stringify({ error: "unavailable" }),
		}),
	);
	await page.goto("/#/");
	await expect(page.locator("[data-hub]")).toBeVisible();
	await expect(page.locator("[data-phase-card]").first()).toBeVisible();
	await expect(page.locator("[data-phase-branch]")).toHaveCount(0);
});

test("environment logs stay escaped text", async ({ page }) => {
	await page.goto(`${phaseUrl(BUILD)}/tab/review`);
	await page.locator("[data-start-dev-server]").click();
	await expect(page.locator("[data-open-dev-server]")).toBeVisible({
		timeout: 30_000,
	});
	await page.goto(`${phaseUrl(BUILD)}/tab/build`);
	await page.setViewportSize({ width: 390, height: 800 });
	const service = page
		.locator("[data-environment-services] .env-service")
		.first();
	await expect(service).toBeVisible();
	const layout = await service.evaluate((row) => {
		const url = row.querySelector("code");
		const logs = row.querySelector(".env-log-toggle");
		if (!url || !logs) return null;
		const urlBox = url.getBoundingClientRect();
		const logsBox = logs.getBoundingClientRect();
		return {
			urlTop: urlBox.top,
			logsTop: logsBox.top,
			urlRight: urlBox.right,
			logsLeft: logsBox.left,
		};
	});
	expect(layout).toBeTruthy();
	expect(Math.abs((layout?.logsTop ?? 0) - (layout?.urlTop ?? 0))).toBeLessThan(
		8,
	);
	expect(layout?.logsLeft ?? 0).toBeGreaterThan(layout?.urlRight ?? 0);
	await page.getByRole("button", { name: "Logs" }).click();
	const logs = page.locator("[data-environment-logs]").first();
	await expect(logs).toBeVisible();
	await expect(logs).not.toContainText("<script>");
});

test("touch can open the branch peek", async ({ browser, baseURL }) => {
	const context = await browser.newContext({
		baseURL,
		hasTouch: true,
		viewport: { width: 390, height: 800 },
	});
	const page = await context.newPage();
	await page.goto("/#/");
	await page.locator("[data-phase-branch]").first().tap();
	await expect(
		page.locator("[data-peek]").filter({ hasText: "Phase environment" }),
	).toBeVisible();
	await context.close();
});

test("seeded listing includes two phase worktrees", async ({ page }) => {
	await page.goto("/#/");
	const listed = await environments(page);
	expect(listed.body.policy).toBe("trusted");
	const phases = listed.body.environments.filter(
		(item: { kind: string }) => item.kind === "phase",
	);
	expect(phases.length).toBeGreaterThanOrEqual(2);
	expect(EFFORT).toBe("e2e-bp");
});

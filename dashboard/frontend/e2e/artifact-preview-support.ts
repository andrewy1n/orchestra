import { test as base, expect, type Page } from "@playwright/test";
import { createServer } from "vite";
import { CSP } from "./blueprint-support.js";

type Fixture = { format: string; mime: string; body: string | Buffer };

export const test = base.extend<object, { previewOrigin: string }>({
	previewOrigin: [
		// biome-ignore lint/correctness/noEmptyPattern: Playwright requires a destructured fixture parameter.
		async ({}, use) => {
			const server = await createServer({ server: { port: 0 } });
			try {
				await server.listen();
				const address = server.httpServer?.address();
				if (!address || typeof address === "string") {
					throw new Error("Preview fixture server has no TCP address");
				}
				await use(`http://127.0.0.1:${address.port}`);
			} finally {
				await server.close();
			}
		},
		{ scope: "worker" },
	],
});

export async function openPreviews(
	page: Page,
	origin: string,
	fixtures: Fixture[],
	thumbnail = false,
) {
	const url = new URL("/artifact-preview-fixture", origin);
	for (const fixture of fixtures)
		url.searchParams.append("format", fixture.format);
	if (thumbnail) url.searchParams.set("thumbnail", "");
	await page.route(url.href, (route) =>
		route.fulfill({
			contentType: "text/html",
			body: `<!doctype html><title>Artifact preview fixtures</title>
<style>section { width: 480px; } .thumbnail { height: 128px; }</style>
<script type="module" src="/src/lib/screens/artifacts/browserFixture.ts"></script>`,
		}),
	);
	await page.route(`${origin}/api/artifacts/content?*`, (route) => {
		const id = new URL(route.request().url()).searchParams.get("revision");
		const fixture = fixtures.find(
			(_, index) => id === `rec-fixture-${index + 1}`,
		);
		if (!fixture) throw new Error(`Unknown fixture ${id}`);
		return route.fulfill({
			contentType: fixture.mime,
			headers: {
				"content-security-policy": CSP,
				"x-content-type-options": "nosniff",
			},
			body: fixture.body,
		});
	});
	await page.goto(url.href);
	await expect(page.locator("[data-fixture]")).toHaveCount(fixtures.length);
}

export async function imageDecoded(page: Page, index: number) {
	const image = page.locator(`[data-fixture="rec-fixture-${index}"] img`);
	await expect(image).toBeVisible();
	await expect
		.poll(() =>
			image.evaluate(
				(node) => node instanceof HTMLImageElement && node.naturalWidth,
			),
		)
		.toBeGreaterThan(0);
}

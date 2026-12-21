import { expect } from "@playwright/test";
import {
	imageDecoded,
	openPreviews,
	test,
} from "./artifact-preview-support.js";

test("renders the nine formats and preserves source", async ({
	page,
	previewOrigin,
}) => {
	const rasters = await page.evaluate(() => {
		const canvas = document.createElement("canvas");
		return ["png", "jpeg", "webp"].map(
			(format) => canvas.toDataURL(`image/${format}`).split(",")[1],
		);
	});
	const fixtures = [
		{ format: "markdown", mime: "text/markdown", body: "# Notes\r\n" },
		{ format: "html", mime: "text/html", body: "<h1>Page</h1>" },
		{ format: "mermaid", mime: "text/plain", body: "graph TD\nA --> B\n" },
		{ format: "json", mime: "application/json", body: '{"count":1}\n' },
		{ format: "text", mime: "text/plain", body: "Plain text\n" },
		{
			format: "svg",
			mime: "image/svg+xml",
			body: '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><circle cx="8" cy="8" r="6"/></svg>',
		},
		...["png", "jpeg", "webp"].map((format, index) => ({
			format,
			mime: `image/${format}`,
			body: Buffer.from(rasters[index], "base64"),
		})),
	];
	await openPreviews(page, previewOrigin, fixtures);
	const sections = page.locator("[data-fixture]");
	await expect(
		sections.nth(0).getByRole("heading", { name: "Notes" }),
	).toBeVisible();
	await expect(
		sections
			.nth(1)
			.frameLocator("iframe")
			.getByRole("heading", { name: "Page" }),
	).toBeVisible();
	for (const index of [3, 6, 7, 8, 9]) await imageDecoded(page, index);
	await expect(sections.nth(3).locator("pre")).toContainText('"count": 1');
	await expect(sections.nth(4).locator("pre")).toHaveText("Plain text");
	for (const index of [0, 1, 2, 3, 5]) {
		const section = sections.nth(index);
		await section.getByRole("button", { name: "Source" }).click();
		expect(await section.locator("pre").textContent()).toBe(
			fixtures[index].body,
		);
	}
	const svg = sections.nth(5);
	await svg.getByRole("button", { name: "Preview" }).click();
	await svg.getByRole("button", { name: "Zoom in" }).press("Enter");
	await expect(svg.getByLabel("Zoom level")).toHaveText("125%");
	await svg.getByRole("button", { name: "Fullscreen" }).press("Enter");
	await expect(svg.getByRole("dialog")).toBeVisible();
	await page.keyboard.press("Escape");
	await expect(svg.getByRole("dialog")).toHaveCount(0);
	await expect(svg.getByRole("button", { name: "Fullscreen" })).toBeFocused();
	await page.context().grantPermissions(["clipboard-read", "clipboard-write"], {
		origin: previewOrigin,
	});
	await svg.getByRole("button", { name: "Copy ref" }).click();
	expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
		"rec-fixture-6",
	);
	await openPreviews(page, previewOrigin, fixtures, true);
	for (const [index, fixture] of fixtures.entries()) {
		const section = sections.nth(index);
		await section.scrollIntoViewIfNeeded();
		if (fixture.format === "html") {
			await expect(
				section.frameLocator("iframe").getByRole("heading", { name: "Page" }),
			).toBeVisible();
		} else if (["markdown", "json", "text"].includes(fixture.format)) {
			expect(await section.locator("pre").textContent()).toBe(fixture.body);
		} else {
			await imageDecoded(page, index + 1);
		}
	}
});

test("reports image and Mermaid failures on cards", async ({
	page,
	previewOrigin,
}) => {
	await openPreviews(
		page,
		previewOrigin,
		[
			{ format: "png", mime: "image/png", body: "broken image" },
			{ format: "mermaid", mime: "text/plain", body: "broken chart" },
		],
		true,
	);
	const errors = page.getByRole("alert");
	await expect(errors.nth(0)).toContainText(
		"rec-fixture-1: Image decode failed",
	);
	await expect(errors.nth(1)).toContainText(
		"rec-fixture-2: Mermaid render failed",
	);
});

const galleryFormats = [
	"md",
	"html",
	"mmd",
	"json",
	"txt",
	"svg",
	"png",
	"jpeg",
	"webp",
];

for (const extension of galleryFormats) {
	test(`opens the stored ${extension} thumbnail and preview`, async ({
		page,
	}) => {
		const subject = `fixture-${extension}`;
		await page.goto(`/#/artifacts?q=${subject}`);
		const link = page.getByRole("link", { name: subject, exact: true });
		const card = page.getByRole("article").filter({ has: link });
		await card.scrollIntoViewIfNeeded();
		if (extension === "html") {
			await expect(card.frameLocator("iframe").locator("#out")).toHaveText(
				"BLOCKED TypeError",
			);
		} else if (["md", "json", "txt"].includes(extension)) {
			await expect(card.locator("pre")).not.toBeEmpty();
		} else {
			await expect
				.poll(() =>
					card
						.locator("img")
						.evaluate((image: HTMLImageElement) => image.naturalWidth),
				)
				.toBeGreaterThan(0);
		}

		await link.click();
		await expect(
			page.getByRole("heading", { name: subject, exact: true }),
		).toBeVisible();
		if (extension === "html") {
			await expect(page.frameLocator("iframe").locator("#out")).toHaveText(
				"BLOCKED TypeError",
			);
		} else if (extension === "md") {
			await expect(
				page.getByRole("heading", { name: "Fixture Markdown" }),
			).toBeVisible();
		} else if (["json", "txt"].includes(extension)) {
			await expect(page.locator("main pre")).not.toBeEmpty();
		} else {
			await expect
				.poll(() =>
					page
						.locator("main img")
						.evaluate((image: HTMLImageElement) => image.naturalWidth),
				)
				.toBeGreaterThan(0);
		}
	});
}

test("fit scales small images to the stage in the preview and fullscreen", async ({
	page,
	previewOrigin,
}) => {
	const png = await page.evaluate(() => {
		const canvas = document.createElement("canvas");
		canvas.width = 16;
		canvas.height = 16;
		return canvas.toDataURL("image/png").split(",")[1];
	});
	await openPreviews(page, previewOrigin, [
		{
			format: "svg",
			mime: "image/svg+xml",
			body: '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><circle cx="8" cy="8" r="6"/></svg>',
		},
		{ format: "png", mime: "image/png", body: Buffer.from(png, "base64") },
	]);
	const fill = (scope: string) =>
		page.locator(scope).evaluate((image) => {
			if (!(image instanceof HTMLImageElement)) throw new Error("not an image");
			const box = image.getBoundingClientRect();
			const scale = Math.min(
				box.width / image.naturalWidth,
				box.height / image.naturalHeight,
			);
			const stage = image.closest(".stage")?.getBoundingClientRect();
			if (!stage) throw new Error("no stage");
			return Math.max(
				(image.naturalWidth * scale) / stage.width,
				(image.naturalHeight * scale) / stage.height,
			);
		});
	for (const index of [1, 2]) {
		await imageDecoded(page, index);
		const section = `[data-fixture="rec-fixture-${index}"]`;
		expect(await fill(`${section} .stage img`)).toBeGreaterThan(0.9);
		await page
			.locator(section)
			.getByRole("button", { name: "Fullscreen" })
			.click();
		expect(await fill(`${section} dialog img`)).toBeGreaterThan(0.9);
		const dialog = page.locator(`${section} dialog`);
		const fitted = await dialog
			.locator("img")
			.evaluate((image) => image.getBoundingClientRect().width);
		await dialog.getByRole("button", { name: "Zoom in" }).click();
		await expect(dialog.getByLabel("Zoom level")).toHaveText("125%");
		const zoomed = await dialog.locator(".image-stage").evaluate((stage) => {
			const image = stage.querySelector("img");
			if (!image) throw new Error("no image");
			stage.scrollTo(0, 0);
			const box = stage.getBoundingClientRect();
			const drawn = image.getBoundingClientRect();
			return {
				width: drawn.width,
				left: drawn.left - box.left,
				top: drawn.top - box.top,
				scrollWidth: stage.scrollWidth,
				scrollHeight: stage.scrollHeight,
				reachWidth: drawn.right - box.left,
				reachHeight: drawn.bottom - box.top,
			};
		});
		expect(zoomed.width).toBeCloseTo(fitted * 1.25, 0);
		expect(zoomed.left).toBeGreaterThanOrEqual(0);
		expect(zoomed.top).toBeGreaterThanOrEqual(0);
		expect(zoomed.scrollWidth).toBeGreaterThanOrEqual(zoomed.reachWidth - 1);
		expect(zoomed.scrollHeight).toBeGreaterThanOrEqual(zoomed.reachHeight - 1);
		await page.keyboard.press("Escape");
	}
	await expect(
		page.locator('[data-fixture="rec-fixture-2"] .stage img'),
	).toHaveCSS("image-rendering", "pixelated");
});

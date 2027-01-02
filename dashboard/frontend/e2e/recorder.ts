/// <reference lib="dom" />
import { expect, type Page } from "@playwright/test";

export const walkthroughViewport = { width: 1280, height: 900 };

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

export async function drawPointer(page: Page): Promise<void> {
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

export async function stableScreenshot(
	page: Page,
	options: { fullPage?: boolean } = {},
): Promise<Buffer> {
	await waitForLoaded(page);
	const shot = {
		animations: "disabled",
		fullPage: options.fullPage ?? true,
	} as const;
	let previous: Buffer | undefined;
	let current = await page.screenshot(shot);
	await expect(async () => {
		previous = current;
		current = await page.screenshot(shot);
		expect(current.equals(previous)).toBe(true);
	}).toPass({ intervals: [250], timeout: 10_000 });
	return current;
}

import { expect } from "@playwright/test";
import type { ArtifactHistoryRevision } from "../src/api-types.js";
import {
	imageDecoded,
	openPreviews,
	test,
} from "./artifact-preview-support.js";

const fixtures = [
	{
		format: "html",
		mime: "text/html",
		body: `<p id="result">Pending</p><script>
const result = document.getElementById("result");
try { top.document.title = "Artifact script ran"; } catch {}
try { top.location = "/artifact-navigation"; } catch {}
fetch("/api/token").then(() => result.textContent = "Read token", () => result.textContent = "Blocked");
</script>`,
	},
	{
		format: "svg",
		mime: "image/svg+xml",
		body: '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><script>top.document.title = "Artifact script ran";</script><rect width="16" height="16"/></svg>',
	},
	{
		format: "markdown",
		mime: "text/markdown",
		body: "<img src=x onerror=\"document.title='Artifact script ran'\">",
	},
	{
		format: "mermaid",
		mime: "text/plain",
		body: 'graph TD\nA["<img src=x onerror=alert(1)>"] --> B\nclick A "javascript:alert(1)"',
	},
];

for (const thumbnail of [false, true]) {
	test(`isolates hostile content in ${thumbnail ? "thumbnails" : "previews and fullscreen"}`, async ({
		page,
		previewOrigin,
	}) => {
		const tokenRequests: string[] = [];
		page.on("request", (request) => {
			if (new URL(request.url()).pathname === "/api/token")
				tokenRequests.push(request.url());
		});
		const dialogs: string[] = [];
		page.on("dialog", (dialog) => {
			dialogs.push(dialog.message());
			void dialog.dismiss();
		});
		await page.addInitScript(() => {
			if (window !== window.top) return;
			new MutationObserver((changes) => {
				for (const change of changes) {
					for (const node of change.addedNodes) {
						if (
							node instanceof Element &&
							(node.matches("svg:not(.lucide)") ||
								node.querySelector("svg:not(.lucide)"))
						) {
							document.documentElement.dataset.artifactSvgInserted = "true";
						}
					}
				}
			}).observe(document, { childList: true, subtree: true });
		});
		await openPreviews(page, previewOrigin, fixtures, thumbnail);
		const sections = page.locator("[data-fixture]");
		const assertIsolated = async (index: number) => {
			const section = sections.nth(index);
			if (index === 0) {
				await expect(section.locator("iframe")).toHaveAttribute(
					"sandbox",
					"allow-scripts",
				);
				await expect(
					section.frameLocator("iframe").locator("#result"),
				).toHaveText("Blocked");
			} else if (index === 2) {
				await expect(section).toContainText("<img src=x");
				await expect(section.locator("img")).toHaveCount(0);
			} else {
				await imageDecoded(page, index + 1);
				await expect(section.locator("svg:not(.lucide)")).toHaveCount(0);
			}
		};
		for (let index = 0; index < fixtures.length; index++) {
			await assertIsolated(index);
			if (!thumbnail) {
				await sections
					.nth(index)
					.getByRole("button", { name: "Fullscreen" })
					.click();
				await assertIsolated(index);
				await page.keyboard.press("Escape");
				await expect(sections.nth(index).getByRole("dialog")).toHaveCount(0);
			}
		}
		await expect(page.locator("html")).not.toHaveAttribute(
			"data-artifact-svg-inserted",
			"true",
		);
		await expect(page).toHaveTitle("Artifact preview fixtures");
		expect(new URL(page.url()).pathname).toBe("/artifact-preview-fixture");
		expect(tokenRequests).toEqual([]);
		expect(dialogs).toEqual([]);
	});
}

for (const extension of ["html", "md", "svg", "mmd"]) {
	test(`isolates stored ${extension} artifacts in side-by-side comparisons`, async ({
		page,
	}) => {
		const subject = `fixture-${extension}`;
		const response = await page.request.get("/api/artifacts/history", {
			params: { subject },
		});
		await expect(response).toBeOK();
		const revisions: ArtifactHistoryRevision[] = await response.json();
		expect(revisions).toHaveLength(2);
		const hash = `#/artifacts/${subject}/compare/${revisions[1].summary.id}/${revisions[0].summary.id}`;
		const artifacts = page.locator("section").filter({
			has: page.getByRole("heading", {
				name: new RegExp(`^${subject}, r[12]$`),
			}),
		});
		const tokenRequests: string[] = [];
		page.on("request", (request) => {
			if (new URL(request.url()).pathname === "/api/token")
				tokenRequests.push(request.url());
		});
		const dialogs: string[] = [];
		page.on("dialog", (dialog) => {
			dialogs.push(dialog.message());
			void dialog.dismiss();
		});
		await page.goto(`/${hash}`);
		await page.getByRole("button", { name: "Side by side" }).click();
		await expect(artifacts).toHaveCount(2);
		for (const view of await artifacts.all()) {
			if (extension === "html") {
				await expect(view.locator("iframe")).toHaveAttribute(
					"sandbox",
					"allow-scripts",
				);
				await expect(view.frameLocator("iframe").locator("#out")).toHaveText(
					"BLOCKED TypeError",
				);
			} else if (extension === "md") {
				await expect(view).toContainText("<img src=x");
				await expect(view.locator("img")).toHaveCount(0);
			} else {
				await expect
					.poll(() =>
						view
							.locator("img")
							.evaluate((image: HTMLImageElement) => image.naturalWidth),
					)
					.toBeGreaterThan(0);
				await expect(
					view.locator("svg:not(.lucide)", { has: page.locator("rect") }),
				).toHaveCount(0);
			}
		}
		expect(dialogs).toEqual([]);
		expect(tokenRequests).toEqual([]);
		await expect(page).toHaveTitle("Orchestra dashboard");
		expect(new URL(page.url()).hash).toBe(hash);
	});
}

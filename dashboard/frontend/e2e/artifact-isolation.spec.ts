import { expect } from "@playwright/test";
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
				await expect(section.locator("svg")).toHaveCount(0);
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
		await expect(page).toHaveTitle("Artifact preview fixtures");
		expect(new URL(page.url()).pathname).toBe("/artifact-preview-fixture");
		expect(tokenRequests).toEqual([]);
		expect(dialogs).toEqual([]);
	});
}

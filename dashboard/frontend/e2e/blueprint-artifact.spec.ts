import { expect, test } from "@playwright/test";
import { CSP, EFFORT, openPhase, openTab } from "./blueprint-support.js";

const PAGE = "design/page.html";

test("@r4 an HTML artifact opens in a sandboxed iframe that cannot read /api/token", async ({
	page,
	request,
}) => {
	await openPhase(page, request, "bp-build");
	await openTab(page, "contract");
	await page.locator(`[data-artifact-button="${PAGE}"]`).click();
	const frame = page.locator(`[data-artifact-view="${PAGE}"] iframe`);
	await expect(frame).toHaveCount(1);
	const sandbox = await frame.getAttribute("sandbox");
	expect(sandbox).toBe("allow-scripts");
	expect(sandbox).not.toContain("allow-same-origin");
	const outcome = page
		.frameLocator(`[data-artifact-view="${PAGE}"] iframe`)
		.locator("#out");
	await expect(outcome).toContainText("BLOCKED");
	await expect(outcome).not.toContainText("READ");
});

test("@r4 a listed path carries the sandbox CSP and nosniff", async ({
	request,
}) => {
	const response = await request.get("/api/artifact", {
		params: { effort: EFFORT, phase: "bp-build", path: PAGE },
	});
	expect(response.status()).toBe(200);
	expect(response.headers()["content-security-policy"]).toBe(CSP);
	expect(response.headers()["x-content-type-options"]).toBe("nosniff");
	expect(response.headers()["content-type"]).toContain("text/html");
	expect(await response.text()).toContain("/api/token");
});

test("@r4 a done phase serves its listed path from main with the same headers", async ({
	request,
}) => {
	const response = await request.get("/api/artifact", {
		params: { effort: EFFORT, phase: "bp-done", path: "design/notes.md" },
	});
	expect(response.status()).toBe(200);
	expect(await response.text()).toContain("Pinned notes.");
	expect(response.headers()["content-security-policy"]).toBe(CSP);
	expect(response.headers()["x-content-type-options"]).toBe("nosniff");
});

for (const [label, phase, path] of [
	["an unlisted path that exists on main", "bp-build", "design/secret.md"],
	["a listed-elsewhere path", "bp-merged", PAGE],
	["a parent path", "bp-build", "../orchestra.toml"],
	["an absolute path", "bp-build", "/etc/passwd"],
	["an unlisted path of a done phase", "bp-done", "design/secret.md"],
	["a phase without a blueprint", "bp-legacy", PAGE],
] as const) {
	test(`@r4 ${label} returns 404`, async ({ request }) => {
		const response = await request.get("/api/artifact", {
			params: { effort: EFFORT, phase, path },
		});
		expect(response.status()).toBe(404);
	});
}

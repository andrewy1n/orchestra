import { expect, test } from "@playwright/test";

test("@r5 the dashboard document refuses injected inline script", async ({
	page,
}) => {
	await page.goto("/");
	await expect(page.locator("#app")).not.toBeEmpty();
	const outcome = await page.evaluate(async () => {
		const violations: string[] = [];
		document.addEventListener("securitypolicyviolation", (event) =>
			violations.push(event.effectiveDirective),
		);
		const host = document.createElement("div");
		host.innerHTML =
			'<img src="data:," onerror="window.__injected = 1"><a id="injected-link" href="javascript:window.__injected = 2">x</a>';
		document.body.append(host);
		const script = document.createElement("script");
		script.textContent = "window.__injected = 3";
		document.body.append(script);
		host.setAttribute("onclick", "window.__injected = 4");
		host.click();
		document.getElementById("injected-link")?.click();
		await new Promise((resolve) => setTimeout(resolve, 200));
		return {
			injected: (window as { __injected?: number }).__injected ?? null,
			violations,
		};
	});
	expect(outcome.injected).toBeNull();
	expect(outcome.violations).toContain("script-src-elem");
	expect(outcome.violations).toContain("script-src-attr");
});

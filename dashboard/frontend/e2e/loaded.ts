import { expect, type Page } from "@playwright/test";

export async function waitForPage(page: Page, label: string): Promise<void> {
	await expect(page.locator(`[data-loading="${label}"]`)).toHaveCount(0);
}

export async function waitForAll(page: Page): Promise<void> {
	await expect(page.locator("[data-loading]")).toHaveCount(0);
}

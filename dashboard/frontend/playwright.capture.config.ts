import { defineConfig } from "@playwright/test";
import e2e from "./playwright.config.ts";

export default defineConfig({
	...e2e,
	testMatch: "**/*.capture.ts",
	retries: 0,
	timeout: 60_000,
});

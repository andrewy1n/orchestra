import { defineConfig, devices } from "@playwright/test";
import { CAPTURE_TEST_TIMEOUT_MS } from "./src/testing/walkthroughLimit.ts";

delete process.env.ORCHESTRA_JOB;

export default defineConfig({
	testDir: "./e2e/tour",
	testMatch: "**/runner.ts",
	fullyParallel: false,
	workers: 1,
	retries: 0,
	forbidOnly: !!process.env.CI,
	reporter: process.env.CI ? "github" : "list",
	timeout: CAPTURE_TEST_TIMEOUT_MS,
	use: {
		headless: true,
		timezoneId: "UTC",
		locale: "en-US",
		launchOptions: {
			args: [
				"--default-tile-height=4096",
				"--default-tile-width=4096",
				"--disable-gpu",
				"--disable-lcd-text",
				"--font-render-hinting=none",
				"--disable-partial-raster",
				"--disable-skia-runtime-opts",
				"--force-color-profile=srgb",
				"--num-raster-threads=1",
			],
		},
	},
	projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});

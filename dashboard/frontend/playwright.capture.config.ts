import { defineConfig, devices } from "@playwright/test";
import { e2ePort } from "./e2e/port.ts";
import e2e from "./playwright.config.ts";
import { CAPTURE_TEST_TIMEOUT_MS } from "./src/testing/walkthroughLimit.ts";

const port = await e2ePort();

export default defineConfig({
	...e2e,
	testMatch: "**/*.capture.ts",
	retries: 0,
	timeout: CAPTURE_TEST_TIMEOUT_MS,
	projects: [
		{
			name: "chromium",
			use: {
				...devices["Desktop Chrome"],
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
		},
	],
	webServer: {
		command: `uv run python e2e/serve.py --work-walkthrough --blueprints --fixed-clock --port ${port}`,
		url: `http://127.0.0.1:${port}`,
		reuseExistingServer: false,
		gracefulShutdown: { signal: "SIGTERM", timeout: 10_000 },
		timeout: 120_000,
	},
});

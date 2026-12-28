import { defineConfig, devices } from "@playwright/test";
import { e2ePort } from "./e2e/port.ts";

// The fixture server writes a temporary store, which canon refuses inside an agent job.
delete process.env.ORCHESTRA_JOB;

const PORT = await e2ePort();
const BASE_URL = `http://127.0.0.1:${PORT}`;

export default defineConfig({
	testDir: "./e2e",
	fullyParallel: false,
	workers: 1,
	forbidOnly: !!process.env.CI,
	reporter: process.env.CI ? "github" : "list",
	use: {
		baseURL: BASE_URL,
		headless: true,
		trace: "retain-on-failure",
		storageState: {
			cookies: [],
			origins: [
				{ origin: BASE_URL, localStorage: [{ name: "theme", value: "light" }] },
			],
		},
	},
	projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
	webServer: {
		command: `uv run python e2e/serve.py --work-walkthrough --blueprints --port ${PORT}`,
		url: BASE_URL,
		reuseExistingServer: false,
		gracefulShutdown: { signal: "SIGTERM", timeout: 10_000 },
		timeout: 120_000,
	},
});

// @vitest-environment node
import { describe, expect, it } from "vitest";

import {
	assertWalkthroughWithinLimit,
	CAPTURE_BUDGET_MS,
	CAPTURE_TEST_TIMEOUT_MS,
	WALKTHROUGH_LIMIT_SECONDS,
} from "./walkthroughLimit";

describe("assertWalkthroughWithinLimit", () => {
	it("passes at 120 seconds", () => {
		expect(() =>
			assertWalkthroughWithinLimit(WALKTHROUGH_LIMIT_SECONDS * 1000),
		).not.toThrow();
	});

	it("throws above the limit", () => {
		expect(() =>
			assertWalkthroughWithinLimit(WALKTHROUGH_LIMIT_SECONDS * 1000 + 1),
		).toThrow();
	});

	it("names the measured time and the limit", () => {
		expect(() => assertWalkthroughWithinLimit(121_400)).toThrow(
			"walkthrough took 121.4 s, over the 120 s limit",
		);
	});
});

describe("CAPTURE_TEST_TIMEOUT_MS", () => {
	it("covers the limit in milliseconds plus the capture budget", () => {
		expect(WALKTHROUGH_LIMIT_SECONDS).toBe(120);
		expect(CAPTURE_BUDGET_MS).toBe(180_000);
		expect(CAPTURE_TEST_TIMEOUT_MS).toBe(
			WALKTHROUGH_LIMIT_SECONDS * 1000 + CAPTURE_BUDGET_MS,
		);
		expect(CAPTURE_TEST_TIMEOUT_MS).toBe(300_000);
		expect(CAPTURE_TEST_TIMEOUT_MS).toBeGreaterThan(
			WALKTHROUGH_LIMIT_SECONDS * 1000,
		);
	});
});

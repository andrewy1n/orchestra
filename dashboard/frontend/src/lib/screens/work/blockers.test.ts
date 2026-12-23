import { describe, expect, it } from "vitest";
import { plainReasons } from "./blockers";

describe("plain blocker reasons", () => {
	it("leaves no colon behind when a failed check gives no detail", () => {
		expect(
			plainReasons(["missing check-at-head:test-canon: "], new Map()),
		).toEqual([{ text: "The test-canon check does not pass", items: [] }]);
	});
});

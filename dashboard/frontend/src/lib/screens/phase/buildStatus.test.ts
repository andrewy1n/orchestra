import { describe, expect, it } from "vitest";
import { deliver } from "../../../testing/deliverFixture";
import { formatDuration, formatTokens, isLive, nodeTone } from "./buildStatus";

describe("build status", () => {
	it("is live only while the run is active", () => {
		expect(isLive(deliver({}))).toBe(true);
		expect(isLive(deliver({ status: "stopped" }))).toBe(false);
		expect(isLive(deliver(null))).toBe(false);
	});

	it("formats durations and token counts", () => {
		expect(formatDuration(3720)).toBe("1h 02m");
		expect(formatDuration(5)).toBe("5s");
		expect(formatTokens(950)).toBe("950");
		expect(formatTokens(12_400)).toBe("12k");
	});

	it("marks a resolved repair outcome as ok", () => {
		expect(nodeTone("resolved")).toBe("ok");
		expect(nodeTone("contract-contradiction")).toBe("bad");
	});
});

import { describe, expect, it } from "vitest";
import { deliver } from "../../../testing/deliverFixture";
import {
	buildStatus,
	formatDuration,
	formatTokens,
	isLive,
	nodeTone,
} from "./buildStatus";

describe("build status", () => {
	it("shows state, pid, stage, flags, and totals for a running run", () => {
		const status = buildStatus(deliver({}), 0);
		expect(status.state).toBe("running");
		expect(status.meta).toEqual(["PID 48219", "wave 2", "--prefer codex-std"]);
		expect(status.metrics).toEqual([
			{ label: "elapsed", value: "14m 22s" },
			{ label: "cost", value: "$1.84" },
			{ label: "tokens", value: "2.1M" },
			{ label: "verify rds", value: "0" },
		]);
	});

	it("advances elapsed time only while the run is live", () => {
		expect(buildStatus(deliver({}), 10).metrics[0]?.value).toBe("14m 32s");
		expect(
			buildStatus(deliver({ status: "stopped" }), 10).metrics[0]?.value,
		).toBe("14m 22s");
	});

	it("reports waiting reason, wait time, and blocker", () => {
		const status = buildStatus(
			deliver(
				{
					status: "waiting",
					waiting_reason: "quota",
					waiting_until: "12:00",
					blocker: "task-a",
				},
				{ wait_s: 90 },
			),
			0,
		);
		expect(status.notes).toEqual([
			"quota until 12:00",
			"waited 1m 30s",
			"blocked: task-a",
		]);
	});

	it("marks a stopped run", () => {
		const status = buildStatus(deliver({ status: "stopped" }), 0);
		expect(status.tone).toBe("bad");
		expect(status.notes[0]).toMatch(/stopped/);
	});

	it("handles a phase with no run", () => {
		const status = buildStatus(deliver(null), 0);
		expect(status.state).toBe("no run");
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

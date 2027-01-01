// @vitest-environment node
import { describe, expect, it } from "vitest";
import type { PhaseResponse } from "./api-types";
import {
	buildPhaseChrome,
	defaultPhaseTab,
	NO_PR_LABEL,
	payloadPhaseTab,
	resolvePhaseTab,
} from "./phaseChrome";
import {
	blueprint,
	phaseResponse,
	progress,
	pullRequest,
	stagesAt,
} from "./testing/phaseFixture";

function atStage(
	current: Parameters<typeof stagesAt>[0],
	pr: ReturnType<typeof pullRequest> | null = null,
	blocked = false,
	items: string[] = [],
): PhaseResponse {
	return phaseResponse(
		{ state: current === "done" ? "done" : "in_progress" },
		{
			current: current === "done" ? "close" : current,
			stages: stagesAt(current, blocked),
			pull_request: pr,
			blockers: { items, more: 0, shown: items, text: items.join("; ") },
		},
	);
}

describe("buildPhaseChrome", () => {
	it("R1 a build phase shows six steps with one current and no PR", () => {
		const chrome = buildPhaseChrome(atStage("build"));
		expect(chrome.steps.map((step) => step.label)).toEqual([
			"Plan",
			"Build",
			"Verify",
			"Land",
			"Merge",
			"Close",
		]);
		expect(chrome.steps.map((step) => step.state)).toEqual([
			"done",
			"current",
			"pending",
			"pending",
			"pending",
			"pending",
		]);
		expect(chrome.pr).toMatchObject({ label: NO_PR_LABEL, tone: "dim" });
		expect(chrome.blockers).toBeNull();
		expect(chrome.outcome).toBeNull();
	});

	it("R1 a draft PR shows its number, warns, and lists blockers", () => {
		const chrome = buildPhaseChrome(
			atStage("land", pullRequest("draft"), true, ["test-canon fails", "R5"]),
		);
		expect(chrome.pr).toMatchObject({ label: "Draft #170", tone: "warn" });
		expect(chrome.steps[3]?.state).toBe("blocked");
		expect(chrome.blockers).toEqual({
			title: "Draft PR blockers",
			items: ["test-canon fails", "R5"],
		});
		expect(chrome.next).toBe("Fix the blockers. Then run deliver again.");
	});

	it("R1 a draft PR with no recorded blockers still shows the card", () => {
		const chrome = buildPhaseChrome(atStage("land", pullRequest("draft")));
		expect(chrome.blockers).toEqual({ title: "Draft PR blockers", items: [] });
	});

	it("R1 an open PR shows an ok badge and the merge instruction", () => {
		const chrome = buildPhaseChrome(atStage("merge", pullRequest("open", 172)));
		expect(chrome.pr).toMatchObject({ label: "Open #172", tone: "ok" });
		expect(chrome.blockers).toBeNull();
		expect(chrome.next).toBe("Review and merge the pull request.");
	});

	it("R1 a merged PR shows the merged badge and the close instruction", () => {
		const chrome = buildPhaseChrome(
			atStage("close", pullRequest("merged", 163)),
		);
		expect(chrome.pr).toMatchObject({ label: "⇄ Merged #163", tone: "merged" });
		expect(chrome.next).toBe("Run close.");
	});

	it("R1 a merged PR ready to close does not read in progress", () => {
		const chrome = buildPhaseChrome(
			phaseResponse(
				{ state: "in_progress" },
				progress({
					current: "close",
					stages: stagesAt("close"),
					pull_request: pullRequest("merged", 163),
					reason: "ready-to-close",
				}),
			),
		);
		expect(chrome.state).toBe("ready to close");
		expect(chrome.stateTone).toBe("merged");
		const gated = buildPhaseChrome(
			phaseResponse(
				{ state: "in_progress" },
				progress({
					current: "close",
					stages: stagesAt("close"),
					pull_request: pullRequest("merged", 163),
					reason: "a human gate is open",
				}),
			),
		);
		expect(gated.state).toBe("ready to close");
		expect(gated.stateTone).toBe("merged");
	});

	it("R1 a blocked stage with blockers shows the card without a PR", () => {
		const chrome = buildPhaseChrome(atStage("verify", null, true, ["review"]));
		expect(chrome.steps[2]?.state).toBe("blocked");
		expect(chrome.blockers).toEqual({ title: "Blockers", items: ["review"] });
	});

	it("R1 a blocked stage with no blockers shows no card", () => {
		expect(buildPhaseChrome(atStage("verify", null, true)).blockers).toBeNull();
	});

	it("R1 a closed PR is bad and an unknown PR state is dim", () => {
		expect(
			buildPhaseChrome(atStage("land", pullRequest("closed"))).pr.tone,
		).toBe("bad");
		expect(
			buildPhaseChrome(atStage("land", pullRequest("unknown"))).pr,
		).toMatchObject({ label: "PR #170", tone: "dim" });
	});

	it("R1 a done phase carries the Outcome as separate notes", () => {
		const payload = phaseResponse(
			{
				state: "done",
				blueprint: blueprint({
					outcome: {
						landed: "- shipped",
						deviations: "- one\n- two",
						deferred: "",
						met_exit_criteria: "",
					},
				}),
			},
			{
				current: "close",
				stages: stagesAt("done"),
				pull_request: pullRequest("merged"),
			},
		);
		const chrome = buildPhaseChrome(payload);
		expect(chrome.done).toBe(true);
		expect(chrome.next).toBe("Closed. Nothing to do.");
		expect(chrome.outcome).toEqual({
			landed: "- shipped",
			deviations: [
				{ head: "one", rest: "" },
				{ head: "two", rest: "" },
			],
			deferred: [],
		});
		expect(chrome.steps.every((step) => step.state === "done")).toBe(true);
	});

	it("leads with the first sentence of the Problem section", () => {
		const chrome = buildPhaseChrome(
			phaseResponse({
				body: "## Problem\n\nIt is slow. It also breaks.\n\n## Approach\n\nFix it.",
			}),
		);
		expect(chrome.lead).toBe("It is slow.");
	});

	it("R1 missing progress gives no steps and a fallback Next line", () => {
		const chrome = buildPhaseChrome(phaseResponse({}, null));
		expect(chrome.steps).toEqual([]);
		expect(chrome.next).toBe("Progress is unavailable.");
		expect(chrome.pr.label).toBe(NO_PR_LABEL);
	});

	it("R1 an unrecognised stage state throws", () => {
		const payload = atStage("plan");
		const first = payload.progress?.stages[0];
		if (first) first.state = "odd";
		expect(() => buildPhaseChrome(payload)).toThrow("Unknown stage state: odd");
	});

	it("R1 an unrecognised pull request state throws", () => {
		const payload = atStage("land", pullRequest("open"));
		const pr = payload.progress?.pull_request;
		if (pr) (pr as { state: string }).state = "weird";
		expect(() => buildPhaseChrome(payload)).toThrow(
			"Unknown pull request state: weird",
		);
	});
});

describe("default phase tab", () => {
	it.each([
		["plan", "contract"],
		["build", "build"],
		["verify", "build"],
		["land", "build"],
		["merge", "build"],
		["close", "build"],
		["", "contract"],
		["unknown", "contract"],
	] as const)("R3 stage %s opens %s", (stage, tab) => {
		expect(defaultPhaseTab(stage, false)).toBe(tab);
	});

	it("R3 a done phase opens Overview at every stage", () => {
		for (const stage of ["plan", "build", "verify", "land", "merge", "close"]) {
			expect(defaultPhaseTab(stage, true)).toBe("build");
		}
	});

	it("R3 a URL tab overrides the default", () => {
		expect(resolvePhaseTab("plan", "build", false)).toBe("plan");
		expect(resolvePhaseTab("contract", "close", false)).toBe("contract");
	});

	it("R3 an unknown URL tab falls back to the default", () => {
		expect(resolvePhaseTab("decisions", "build", false)).toBe("build");
		expect(resolvePhaseTab(undefined, "merge", false)).toBe("build");
	});

	it("R3 the payload tab reads the stage and the done state", () => {
		expect(payloadPhaseTab(atStage("verify"), undefined)).toBe("build");
		expect(payloadPhaseTab(atStage("done"), undefined)).toBe("build");
		expect(payloadPhaseTab(atStage("done"), "review")).toBe("review");
		expect(payloadPhaseTab(atStage("done"), "proof")).toBe("review");
		expect(payloadPhaseTab(phaseResponse({}, null), undefined)).toBe(
			"contract",
		);
	});
});

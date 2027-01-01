// @vitest-environment jsdom

import { type Component, flushSync, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PhaseResponse } from "./api-types";
import { deliver } from "./testing/deliverFixture";
import pins from "./testing/fixtures/http_pins.json";
import { mountApp } from "./testing/mountApp";
import { blueprint, phaseResponse, pullRequest } from "./testing/phaseFixture";
import { story } from "./testing/storyFixture";

const RECORDED: Record<string, { status: number; body: unknown }> = pins;

function respond(url: URL, phase: PhaseResponse): unknown {
	switch (url.pathname) {
		case "/api/snapshot":
			return RECORDED.snapshot?.body;
		case "/api/deliver":
			return deliver({});
		case "/api/deliver/story":
			return story({ phase: "p-one" });
		case "/api/phase":
			return phase;
		case "/api/environments":
			return {
				environments: [],
				host: { ownership: true, reason: "", sandbox: true },
				policy: "missing",
				policy_revision: "",
				reason: "",
			};
		default:
			return {};
	}
}

let mounted: ReturnType<typeof mountApp> | undefined;

async function showPhase(phase: PhaseResponse): Promise<string> {
	vi.stubGlobal(
		"fetch",
		vi.fn(
			async (input: RequestInfo | URL) =>
				new Response(
					JSON.stringify(respond(new URL(String(input), "http://x"), phase)),
				),
		),
	);
	window.location.hash = "#/phase/alpha/p-one";
	const module = await import("./App.svelte");
	mounted = mountApp(module.default as Component);
	await mounted;
	for (let i = 0; i < 4; i += 1) {
		await vi.advanceTimersByTimeAsync(0);
		flushSync();
	}
	return document.querySelector(".error-note")?.textContent ?? "";
}

beforeEach(() => {
	document.body.innerHTML = "";
	vi.useFakeTimers();
	vi.spyOn(console, "error").mockImplementation(() => undefined);
});

afterEach(async () => {
	if (mounted) unmount((await mounted).instance);
	mounted = undefined;
	document.body.innerHTML = "";
	vi.useRealTimers();
	vi.unstubAllGlobals();
	vi.restoreAllMocks();
});

describe("phase page with an unknown value", () => {
	it("shows the error note for an unknown stage state", async () => {
		const payload = phaseResponse({ blueprint: blueprint() });
		const first = payload.progress?.stages[0];
		if (first) first.state = "odd";
		expect(await showPhase(payload)).toContain("Unknown stage state: odd");
		expect(document.querySelector("[data-phase-title]")).toBeNull();
	});

	it("shows the error note for an unknown requirement status", async () => {
		const payload = phaseResponse({
			blueprint: blueprint({
				requirements: [
					{
						id: "R1",
						text: "t",
						proof_intent: "",
						status: "odd",
						work_items: [],
					},
				],
			}),
		});
		expect(await showPhase(payload)).toContain(
			"Unknown requirement status: odd",
		);
	});

	it("shows the error note for an unknown check result", async () => {
		const payload = phaseResponse({
			blueprint: blueprint({
				checks_revision: "abcdef1234",
				checks: [{ name: "t", run: { result: "passed" } as never }],
			}),
		});
		expect(await showPhase(payload)).toContain("Unknown check result: passed");
	});

	it("shows the error note for an unknown pull request state", async () => {
		const payload = phaseResponse({ blueprint: blueprint() }, {});
		const pr = pullRequest("open");
		if (payload.progress)
			payload.progress.pull_request = { ...pr, state: "weird" as never };
		expect(await showPhase(payload)).toContain(
			"Unknown pull request state: weird",
		);
	});

	it("renders the page for known values", async () => {
		const payload = phaseResponse({ blueprint: blueprint() });
		expect(await showPhase(payload)).toBe("");
		expect(document.querySelector("[data-phase-title]")).not.toBeNull();
	});
});

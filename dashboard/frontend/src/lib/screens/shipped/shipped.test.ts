// @vitest-environment jsdom
import { flushSync } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../../../App.svelte";
import type { ShippedChange, ShippedResponse } from "../../../api-types";
import { type MountedApp, mountApp } from "../../../testing/mountApp";
import { localTime, RUNS_NOW } from "../../../testing/runsFixture";
import { shippedChange, shippedPhase } from "../../../testing/shippedFixture";

let app: MountedApp | undefined;
let answers: ShippedResponse[] = [];

beforeEach(() => {
	window.location.hash = "#/shipped";
	localStorage.clear();
	vi.useFakeTimers();
	vi.setSystemTime(RUNS_NOW);
});

afterEach(() => {
	app?.unmount();
	app = undefined;
	vi.useRealTimers();
	vi.unstubAllGlobals();
});

async function openShipped(...responses: ShippedResponse[]): Promise<void> {
	answers = responses;
	vi.stubGlobal("fetch", async (url: string) => {
		const path = new URL(url, "http://x").pathname;
		const json = (value: unknown) =>
			new Response(JSON.stringify(value), {
				headers: { "content-type": "application/json" },
			});
		if (path === "/api/shipped")
			return json(answers.length > 1 ? answers.shift() : answers[0]);
		if (path === "/api/token") return json({ token: "t" });
		if (path === "/api/hub")
			return json({ work_next: [], needs_you: [], active_phases: [] });
		return json([]);
	});
	app = await mountApp(App);
}

const available = (...changes: ShippedChange[]): ShippedResponse => ({
	state: "available",
	changes,
});
const all = (selector: string) => [
	...document.querySelectorAll<HTMLElement>(selector),
];
const text = (selector: string) =>
	document.querySelector(selector)?.textContent?.replace(/\s+/g, " ").trim() ??
	"";

const phaseChange = shippedChange({
	number: 9,
	kind: "phase",
	scope: "",
	phase: shippedPhase(),
});

describe("Shipped page", () => {
	it("opens the phase page from a phase card and GitHub from a change", async () => {
		await openShipped(available(phaseChange, shippedChange({ number: 8 })));
		const card = document.querySelector(
			'[data-shipped-phase="save-filters"] a',
		);
		expect(card?.getAttribute("href")).toBe(
			"#/phase/saved-filters/save-filters",
		);
		expect(text('[data-shipped-phase="save-filters"]')).toBe(
			"Save the filters #9 3 requirements proven 5 tasks +120−14",
		);
		const change = document.querySelector('[data-change="8"]');
		expect(change?.getAttribute("href")).toBe("https://github.com/o/r/pull/8");
		expect(change?.textContent?.trim()).toBe("Remember the last filter #8");
	});

	it("folds the internal changes", async () => {
		await openShipped(
			available(
				shippedChange({ number: 3, kind: "internal" }),
				shippedChange({ number: 2, kind: "internal" }),
			),
		);
		const fold = document.querySelector<HTMLDetailsElement>("main details");
		expect(fold?.open).toBe(false);
		expect(fold?.querySelector("summary")?.textContent).toBe(
			"2 internal changes",
		);
	});

	it("filters the changes and hides the empty days", async () => {
		await openShipped(
			available(
				phaseChange,
				shippedChange({ number: 4, merged_at: localTime(6, 9) }),
			),
		);
		expect(all("[data-shipped-day]")).toHaveLength(2);
		document.querySelector<HTMLElement>('[data-filter="phases"]')?.click();
		flushSync();
		expect(all("[data-shipped-day]")).toHaveLength(1);
		expect(all("[data-change]")).toHaveLength(0);
	});

	it("shows one week of days first", async () => {
		await openShipped(
			available(
				...Array.from({ length: 9 }, (_, index) =>
					shippedChange({
						number: 50 - index,
						merged_at: localTime(20 - index, 9),
					}),
				),
			),
		);
		expect(all("[data-shipped-day]")).toHaveLength(7);
		expect(text("[data-shipped-more]")).toBe("Show 2 more days");
		document.querySelector<HTMLElement>("[data-shipped-more]")?.click();
		flushSync();
		expect(all("[data-shipped-day]")).toHaveLength(9);
	});

	it("marks where the last visit ended", async () => {
		localStorage.setItem(
			"shipped-last-visit",
			String(Date.parse(localTime(6, 12))),
		);
		await openShipped(
			available(
				phaseChange,
				shippedChange({ number: 4, merged_at: localTime(6, 9) }),
			),
		);
		const mark = document.querySelector("[data-shipped-seen]");
		expect(mark?.nextElementSibling?.textContent).toContain("Tuesday, Jan 6");
		expect(localStorage.getItem("shipped-last-visit")).toBe(String(RUNS_NOW));
	});

	it("waits for the first GitHub answer and then shows it", async () => {
		await openShipped(
			{ state: "loading", changes: [] },
			available(phaseChange),
		);
		expect(all('[data-loading-skeleton="shipped"]')).toHaveLength(1);
		await vi.advanceTimersByTimeAsync(2_100);
		flushSync();
		expect(all("[data-shipped-phase]")).toHaveLength(1);
	});

	it.each<[ShippedResponse["state"], string, string]>([
		[
			"unavailable",
			'main [role="alert"]',
			"GitHub did not answer, so the merged pull requests are unknown.",
		],
		[
			"off",
			"[data-shipped-empty]",
			"This project does not land its work through GitHub pull requests.",
		],
		["available", "[data-shipped-empty]", "No pull request is merged yet."],
	])(
		"explains an empty page when GitHub is %s",
		async (state, selector, message) => {
			await openShipped({ state, changes: [] });
			expect(text(selector)).toBe(message);
		},
	);
});

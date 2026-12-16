// @vitest-environment jsdom

import { flushSync, mount, unmount } from "svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import { deliver, taskAttempt } from "../../../testing/deliverFixture";
import { blueprint } from "../../../testing/phaseFixture";
import { headCheck, repairRound } from "../../../testing/stabilizeFixture";
import StabilizeView from "./StabilizeView.svelte";
import { buildStabilize } from "./stabilizeModel";

const pass = (name: string) => headCheck(name, "pass");
const fail = (name: string) => headCheck(name, "fail");

const rounds = [
	repairRound(1, {
		outcome: "partial",
		lanes: ["tests"],
		before: [fail("tests"), fail("types")],
		after: [fail("tests"), pass("types")],
	}),
	repairRound(2, {
		outcome: "stalled",
		before: [fail("tests"), pass("types")],
		after: [fail("tests"), fail("types")],
	}),
];

let mounted: ReturnType<typeof mount> | undefined;
const picked: string[] = [];

function show(
	bp = blueprint({ repair_rounds: rounds }),
	width = 0,
	repairs = true,
) {
	vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(width);
	const data = {
		...deliver(null),
		task_attempts: repairs
			? [
					taskAttempt({
						role: "repair",
						task: "r2-tests",
						model: "claude-sonnet-5-5",
						cost_usd: 0.3,
						duration_s: 61,
					}),
				]
			: [],
	};
	mounted = mount(StabilizeView, {
		target: document.body,
		props: {
			model: buildStabilize(bp, data),
			onselect: (id: string) => picked.push(id),
		},
	});
	flushSync();
}

const q = (selector: string) => document.querySelector<HTMLElement>(selector);
const text = (selector: string) => q(selector)?.textContent?.trim();

afterEach(() => {
	if (mounted) unmount(mounted);
	mounted = undefined;
	picked.length = 0;
	document.body.innerHTML = "";
	vi.restoreAllMocks();
});

describe("Stabilize view", () => {
	it("selects the latest round by default and shows its detail", () => {
		show();
		expect(q('[data-round-column="2"]')?.dataset.selected).toBe("true");
		expect(q('[data-round-column="1"]')?.dataset.selected).toBe("false");
		expect(q("[data-round-detail]")?.dataset.roundDetail).toBe("2");
		expect(text("[data-round-outcome-text]")).toBe("Stalled");
		expect(text('[data-fact="start"]')).toBe("1 failing");
		expect(text('[data-fact="end"]')).toBe("2 failing");
		expect(text('[data-fact="revision"]')).toBe("base200 → result2");
		expect(text('[data-fact="cost"]')).toBe("$0.30");
		expect(text('[data-fact="duration"]')).toBe("1m 00s");
		expect(text('[data-check-group="broke"]')).toContain("types");
		expect(text('[data-check-group="failing"]')).toContain("tests");
		expect(text("[data-round-lanes]")).toContain("Sonnet 5.5");
	});

	it("moves the selection and detail to a clicked column", () => {
		show();
		q('[data-round-column="1"] button')?.click();
		flushSync();
		expect(q('[data-round-column="1"]')?.dataset.selected).toBe("true");
		expect(q("[data-round-detail]")?.dataset.roundDetail).toBe("1");
		expect(text('[data-fact="end"]')).toBe("1 failing");
	});

	it("labels each color-only cell for assistive technology", () => {
		show();
		const cell = q('[data-cell="1:types"]');
		expect(cell?.textContent).toBe("");
		expect(cell?.getAttribute("aria-label")).toBe("types, round 1: Fixed");
		expect(q('[data-cell="2:types"]')?.dataset.state).toBe("broke");
	});

	it("selects a check or lane through the shared inspector id space", () => {
		show();
		q('[data-cell="2:tests"]')?.click();
		q("[data-lane] button")?.click();
		expect(picked).toEqual([
			"stabilize:check:2:tests",
			"stabilize:lane:2:tests",
		]);
	});

	it("shows a plain check list before any repair round", () => {
		show(blueprint({ checks: [pass("lint"), fail("tests")] }), 0, false);
		expect(q("[data-stabilize-matrix]")).toBeNull();
		expect(
			[...document.querySelectorAll("[data-initial-check]")].map((item) =>
				item.textContent?.replace(/\s+/g, " ").trim(),
			),
		).toEqual(["lint pass", "tests fail"]);
	});

	it("stacks the detail below the matrix at narrow width", () => {
		show(undefined, 390);
		expect(q(".stabilize-view")?.dataset.layout).toBe("stacked");
	});

	it("puts the detail beside the matrix at wide width", () => {
		show(undefined, 1400);
		expect(q(".stabilize-view")?.dataset.layout).toBe("split");
	});
});

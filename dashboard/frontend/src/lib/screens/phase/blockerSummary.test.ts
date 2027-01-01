// @vitest-environment node
import { describe, expect, it } from "vitest";
import { ciNote, humanizeBlocker, summarizeBlockers } from "./blockerSummary";

describe("ciNote", () => {
	it("names the checks that a merge waits for", () => {
		expect(
			ciNote(
				"web (15368): required CI check is pending; e2e (15368): required CI result is missing",
			),
		).toBe("Waiting for 2 CI checks: web, e2e");
		expect(ciNote("e2e: required CI check is pending")).toBe(
			"Waiting for 1 CI check: e2e",
		);
	});

	it("keeps a timeout, a failure and other reasons apart", () => {
		expect(
			humanizeBlocker(
				"CI timed out: web (15368): required CI check is pending; waiting for rerun results",
			),
		).toBe("Timed out on 1 CI check: web. Waiting for rerun results");
		expect(humanizeBlocker("web (15368): required CI check failed")).toBe(
			"Failed 1 CI check: web",
		);
	});

	it("leaves other text alone", () => {
		expect(ciNote("quota")).toBeNull();
	});
});

describe("summarizeBlockers", () => {
	it("groups multiple check-at-head failures into one summary and a check list", () => {
		const summary = summarizeBlockers([
			"missing check-at-head:test-canon: exited 1",
			"missing check-at-head:test-dashboard: no check-run at head",
			"missing check-at-head:lint-ruff: exited 1",
			"missing reviewer-pass-at-head: no review check-run",
		]);
		expect(summary.headline).toEqual([
			"3 checks failing or not yet run at HEAD",
			"Review not passing — no review check-run",
		]);
		expect(summary.checks).toEqual([
			{ name: "test-canon", detail: "exited 1" },
			{ name: "test-dashboard", detail: "not run at HEAD" },
			{ name: "lint-ruff", detail: "exited 1" },
		]);
		expect(summary.overflow).toEqual([]);
		expect(summary.totalCount).toBe(2);
	});

	it("keeps a single check failure inline without an extra disclosure", () => {
		const summary = summarizeBlockers(["test-canon fails"]);
		expect(summary.headline).toEqual(["test-canon fails"]);
		expect(summary.checks).toEqual([]);
		expect(summary.overflow).toEqual([]);
	});

	it("humanizes work-items and generic missing gate terms and caps headline items at 3", () => {
		const summary = summarizeBlockers([
			"missing work-items-done: 2 open",
			"missing plan-block-obligations-at-head: stale",
			"Needs human sign-off",
			"Extra blocker four",
		]);
		expect(summary.headline).toEqual([
			"Unfinished work items — 2 open",
			"Plan block obligations at head — stale",
			"Needs human sign-off",
		]);
		expect(summary.overflow).toEqual(["Extra blocker four"]);
	});

	it("humanizes individual blockers for compact cards", () => {
		expect(
			humanizeBlocker("missing check-at-head:test-score: no check-run at head"),
		).toBe("test-score not run at HEAD");
		expect(humanizeBlocker("missing reviewer-pass-at-head")).toBe(
			"Review not passing at HEAD",
		);
	});
});

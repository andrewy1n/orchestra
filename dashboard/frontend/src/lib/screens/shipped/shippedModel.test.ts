// @vitest-environment node
import { describe, expect, it } from "vitest";
import { localTime } from "../../../testing/runsFixture";
import { shippedChange, shippedPhase } from "../../../testing/shippedFixture";
import {
	changeFilters,
	filterChanges,
	requirementsText,
	seenDay,
	shippedDays,
} from "./shippedModel";

const phase = shippedChange({
	number: 9,
	kind: "phase",
	scope: "",
	phase: shippedPhase(),
});

describe("shipped model", () => {
	it("groups the changes of a local day by what they mean to the reader", () => {
		const [today, before] = shippedDays([
			phase,
			shippedChange({ number: 8 }),
			shippedChange({ number: 7, kind: "fix", merged_at: localTime(7, 0, 5) }),
			shippedChange({
				number: 6,
				kind: "internal",
				merged_at: localTime(6, 23),
			}),
			shippedChange({ number: 5, kind: "other", merged_at: localTime(6, 1) }),
		]);
		expect(today).toMatchObject({ label: "Wednesday, Jan 7", count: 3 });
		expect(today?.phases.map(({ change }) => change.number)).toEqual([9]);
		expect(today?.features.map(({ number }) => number)).toEqual([8]);
		expect(today?.fixes.map(({ number }) => number)).toEqual([7]);
		expect(before?.internal.map(({ number }) => number)).toEqual([6]);
		expect(before?.others.map(({ number }) => number)).toEqual([5]);
	});

	it("puts each change behind exactly one filter", () => {
		const scopes = ["a", "a", "b", "b", "c", "c", "d", "d", "e", "e", "f", ""];
		const changes = [
			phase,
			...scopes.map((scope, index) =>
				shippedChange({ number: 20 + index, scope }),
			),
		];
		const filters = changeFilters(changes);
		expect(filters.map(({ label, count }) => [label, count])).toEqual([
			["All", 13],
			["Phases", 1],
			["A", 2],
			["B", 2],
			["C", 2],
			["D", 2],
			["E", 2],
			["Other", 2],
		]);
		for (const { value, count } of filters)
			expect(filterChanges(changes, value)).toHaveLength(count);
		const parts = filters.slice(1).map(({ count }) => count);
		expect(parts.reduce((sum, count) => sum + count, 0)).toBe(changes.length);
	});

	it("leaves out a filter that has nothing to show", () => {
		expect(changeFilters([shippedChange()]).map(({ label }) => label)).toEqual([
			"All",
			"Dashboard",
		]);
	});

	it("marks the last visit only when newer days come before it", () => {
		const days = shippedDays([
			shippedChange({ number: 3, merged_at: localTime(7, 9) }),
			shippedChange({ number: 2, merged_at: localTime(6, 9) }),
			shippedChange({ number: 1, merged_at: localTime(5, 9) }),
		]);
		const at = (day: number) => Date.parse(localTime(day, 12));
		expect(seenDay(days, null)).toBe("");
		expect(seenDay(days, at(8))).toBe("");
		expect(seenDay(days, at(6))).toBe(days[1]?.key);
		expect(seenDay(days, at(1))).toBe("");
	});

	it("says how many requirements are proven", () => {
		expect(requirementsText(shippedPhase())).toBe("3 requirements proven");
		expect(requirementsText(shippedPhase({ requirements_proven: 1 }))).toBe(
			"1 of 3 requirements proven",
		);
	});
});

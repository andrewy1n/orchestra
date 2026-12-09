import { describe, expect, it } from "vitest";
import { blueprint } from "../../../testing/phaseFixture";
import { NO_PLAN, planModel } from "./planModel";

describe("plan model", () => {
	it("returns the Implementation Plan", () => {
		expect(
			planModel(blueprint({ implementation_plan: "### A\n- b\n" })).body,
		).toBe("### A\n- b");
	});

	it("notes an empty plan", () => {
		expect(planModel(blueprint()).body).toBe(NO_PLAN);
	});
});

import { describe, expect, it } from "vitest";
import { blueprint } from "../../../testing/phaseFixture";
import { contractModel, requirementPill } from "./contractModel";

describe("contract model", () => {
	it("maps requirement status to a pill", () => {
		expect(requirementPill("proven")).toEqual({ label: "proven", tone: "ok" });
		expect(requirementPill("built").label).toBe("built");
		expect(requirementPill("building").label).toBe("building");
		expect(requirementPill(null)).toEqual({
			label: "not started",
			tone: "dim",
		});
	});

	it("lists requirements with proof and tasks", () => {
		const model = contractModel(
			blueprint({
				requirements: [
					{
						id: "R1",
						text: "Do **it**",
						proof_intent: "A test",
						status: "built",
						work_items: ["a", "b"],
					},
					{
						id: "R2",
						text: "More",
						proof_intent: "",
						status: null,
						work_items: [],
					},
				],
				non_goals: "- nothing",
			}),
			"e",
			"p",
		);
		expect(model.requirements[0]).toMatchObject({
			id: "R1",
			statusLabel: "built",
			proof: "A test",
			tasks: "a, b",
		});
		expect(model.requirements[1]).toMatchObject({
			statusLabel: "not started",
			proof: "none",
			tasks: "none",
		});
		expect(model.nonGoals).toBe("- nothing");
	});

	it("splits pinned diagrams from other artifacts", () => {
		const model = contractModel(
			blueprint({ artifacts: ["x/flow.mmd", "x/page.html", "x/n.md"] }),
			"e",
			"p",
		);
		expect(model.artifacts.map((a) => a.kind)).toEqual([
			"diagram",
			"html",
			"markdown",
		]);
		expect(model.diagrams.map((a) => a.path)).toEqual(["x/flow.mmd"]);
	});
});

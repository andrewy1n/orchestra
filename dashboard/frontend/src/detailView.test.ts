// @vitest-environment node
import { describe, expect, it } from "vitest";

import { detailView } from "./detailView";

describe("detailView", () => {
	it("renders phase overview without dumping JSON", () => {
		const view = detailView(
			"phase",
			{
				detail: {
					subject: "web-dashboard",
					title: "Web dashboard",
					state: "in_progress",
					body: "Phase body marker",
					spec_body: "Spec marker",
				},
				tabs: ["overview", "spec"],
				decisions: { groups: [] },
			},
			"overview",
		);
		expect(view.who).toBe("Web dashboard");
		expect(view.sections[0]?.body).toContain("Phase body marker");
		expect(view.probe).toContain('"overview"');
		expect(view.probe).not.toMatch(/"detail"\s*:/);
	});

	it("switches phase tab to specification body", () => {
		const view = detailView(
			"phase",
			{
				detail: {
					title: "Web dashboard",
					body: "overview",
					spec_body: "Spec marker",
				},
				tabs: ["overview", "spec"],
			},
			"spec",
		);
		expect(view.sections[0]?.title).toBe("Specification");
		expect(view.sections[0]?.body).toContain("Spec marker");
	});

	it("backlog overlay shows idea fields", () => {
		const view = detailView("backlog", {
			item: {
				id: "b1",
				subject: "park-me",
				text: "parked work",
				status: "open",
				source: "chat",
				kind: "repair",
				labels: ["docs", "security"],
				area: "billing",
				state: "open",
			},
		});
		const chips = view.chips.map((chip) => chip.label);
		expect(chips).toEqual(
			expect.arrayContaining([
				"kind: repair",
				"label: docs",
				"label: security",
				"area: billing",
			]),
		);
		const areaChip = view.chips.find((chip) => chip.label === "area: billing");
		expect(areaChip?.href).toBe("#/area/billing");
		expect(view.chips.find((chip) => chip.label === "kind: repair")?.href).toBe(
			undefined,
		);
		const body = view.sections[0]?.body ?? "";
		expect(body).toContain("- kind: repair");
		expect(body).toContain("- labels: docs, security");
		expect(body).toContain("- area: billing");
		expect(body).toContain("- state: open");
		expect(view.probe).toContain("billing");
	});

	it("backlog overlay omits idea fields the idea does not have", () => {
		const view = detailView("backlog", {
			item: {
				id: "b2",
				subject: "bare",
				text: "bare idea",
				status: "open",
				source: "",
				kind: "",
				labels: [],
				area: "",
				state: "open",
			},
		});
		const body = view.sections[0]?.body ?? "";
		expect(body).not.toContain("kind:");
		expect(body).not.toContain("labels:");
		expect(body).not.toContain("area:");
		expect(body).toContain("- state: open");
	});

	it("formats task links as list items and strips duplicate Description heading", () => {
		const view = detailView("task", {
			detail: {
				id: "t1",
				subject: "t1",
				title: "Sample task",
				status: "ready",
				description:
					"## Description\n\nDo the thing.\n\n## Approach\n\nKeep it small.",
				depends_on: [{ title: "Upstream task" }],
				blocks: [{ title: "Downstream task" }],
				requirements: ["Requirement R1"],
			},
		});
		expect(view.sections[0]?.body).toBe(
			"Do the thing.\n\n## Approach\n\nKeep it small.",
		);
		expect(view.sections[1]?.body).toBe(
			"- **Depends on:** Upstream task\n- **Blocks:** Downstream task\n- **Requirement:** Requirement R1",
		);
	});
});

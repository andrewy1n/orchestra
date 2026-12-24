// @vitest-environment node
import { describe, expect, it } from "vitest";

import { detailView } from "./detailView";

describe("detailView", () => {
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
		expect(chips).toEqual(["Repair", "docs", "security", "billing"]);
		const areaChip = view.chips.find((chip) => chip.label === "billing");
		expect(areaChip?.href).toBe("#/area/billing");
		expect(view.chips.find((chip) => chip.label === "Repair")?.href).toBe(
			undefined,
		);
		expect(view.ctx).toBe("Open idea, from chat");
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
		expect(view.chips).toEqual([]);
		expect(view.ctx).toBe("Open idea");
	});

	it("titles an idea with its first sentence and shows the rest as the body", () => {
		const view = detailView("backlog", {
			item: {
				id: "b3",
				subject: "measure-reviews",
				text: "Measure the reviews. Compare them by category.",
				body: "Measure the reviews. Compare them by category.\n",
				status: "open",
				source: "",
				kind: "",
				labels: [],
				area: "",
				state: "open",
			},
		});
		expect(view.who).toBe("Measure the reviews.");
		expect(view.subject).toBe("measure-reviews");
		expect(view.sections).toEqual([
			{ title: "", body: "Compare them by category." },
		]);
	});

	it("drops the body heading that repeats the idea title", () => {
		const view = detailView("backlog", {
			item: {
				id: "b4",
				subject: "hover-panel",
				text: "Hover panel",
				body: "# Hover panel\n\nShow the first lines.\n",
				status: "open",
				source: "",
				kind: "",
				labels: [],
				area: "",
				state: "open",
			},
		});
		expect(view.who).toBe("Hover panel");
		expect(view.sections[0]?.body).toBe("Show the first lines.");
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

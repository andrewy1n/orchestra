// @vitest-environment node
import { describe, expect, it } from "vitest";

import { detailView } from "./detailView";

describe("detailView", () => {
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

import { describe, expect, it } from "vitest";
import { ideaDetail } from "./ideas";

describe("ideaDetail", () => {
	it("keeps the rest of the text when the body is empty", () => {
		expect(ideaDetail("Measure reviews. Compare them.", "")).toBe(
			"Compare them.",
		);
	});

	it("keeps the rest of the text when the body holds only a heading", () => {
		expect(ideaDetail("Measure reviews. Compare them.", "# Reviews\n")).toBe(
			"Compare them.",
		);
	});

	it("is empty when the title says everything", () => {
		expect(ideaDetail("Measure reviews", "Measure reviews\n")).toBe("");
	});
});

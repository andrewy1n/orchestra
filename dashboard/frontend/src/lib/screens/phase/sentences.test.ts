import { describe, expect, it } from "vitest";
import {
	firstParagraph,
	listItems,
	markdownSection,
	splitSentence,
} from "./sentences";

describe("splitSentence", () => {
	it("splits after the first sentence", () => {
		expect(splitSentence("One thing. Another thing.")).toEqual({
			head: "One thing.",
			rest: "Another thing.",
		});
	});

	it("keeps file names and versions whole", () => {
		expect(splitSentence("Edit `a.py` in v1.2 today. Then stop.").head).toBe(
			"Edit `a.py` in v1.2 today.",
		);
	});

	it("does not cut inside code or bold text", () => {
		const text = "Run `x. Y` now";
		expect(splitSentence(text)).toEqual({ head: text, rest: "" });
	});
});

describe("record text", () => {
	it("reads one section and stops at the next heading", () => {
		const body = "## Problem\n\nIt is slow.\n\n## Approach\n\nFix it.";
		expect(markdownSection(body, "Problem")).toBe("It is slow.");
		expect(markdownSection(body, "Outcome")).toBe("");
	});

	it("returns prose with no bullets as one item", () => {
		expect(listItems("Nothing else.")).toEqual(["Nothing else."]);
		expect(listItems("- one\n- two\n  - nested")).toEqual([
			"one",
			"two\n  - nested",
		]);
	});

	it("stops the first paragraph at a list", () => {
		expect(firstParagraph("The rule.\n- Pre: x")).toBe("The rule.");
	});
});

import { describe, expect, it } from "vitest";
import { ideaHref, ideasHref, ideaTitle, readIdeaFilters } from "./ideas";
import { parseRoute } from "./router";

describe("idea routes", () => {
	it("links one idea by its subject, encoded", () => {
		expect(ideaHref("park-me")).toBe("#/ideas/park-me");
		expect(ideaHref("a/b c")).toBe("#/ideas/a%2Fb%20c");
	});

	it("keeps the area filter, and the empty area, in the address", () => {
		expect(ideasHref(null)).toBe("#/ideas");
		expect(ideasHref("billing")).toBe("#/ideas?area=billing");
		expect(readIdeaFilters(parseRoute("#/ideas?area=billing"))).toEqual({
			area: "billing",
		});
		expect(readIdeaFilters(parseRoute("#/ideas?area="))).toEqual({ area: "" });
		expect(readIdeaFilters(parseRoute("#/ideas"))).toEqual({ area: null });
	});

	it("opens the idea page for an old backlog link", () => {
		const route = parseRoute("#/backlog/refunds/rec-1234");
		expect(route.name).toBe("ideas");
		expect(route.parts).toEqual(["ideas", "rec-1234"]);
		expect(route.raw).toBe("ideas/rec-1234");
	});

	it("titles an idea with its first sentence", () => {
		expect(ideaTitle("Measure the reviews. Compare them.")).toBe(
			"Measure the reviews.",
		);
	});
});

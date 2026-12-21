import { describe, expect, it } from "vitest";
import type { ArtifactLibraryEntry } from "../../../api-types";
import { artifactHref, artifactRoute, parseRoute } from "../../../router";
import {
	filterLibrary,
	libraryFilters,
	libraryHref,
	linkedArtifacts,
} from "./libraryModel";

const entry: ArtifactLibraryEntry = {
	subject: "review.v1",
	latest: {
		id: "rec-1",
		title: "Review draft",
		format: "svg",
		recorded_at: "2026-01-01T00:00:00Z",
		digest: "sha256:fixture",
		byte_count: 12,
	},
	efforts: ["dashboard"],
	phases: [],
	ideas: ["rich-previews"],
	pinned_by: [{ effort: "delivery", phase: "library", revisions: ["rec-1"] }],
	revision_count: 1,
};

describe("artifact routes and filters", () => {
	it("round trips encoded subjects and revisions", () => {
		expect(
			artifactRoute(
				parseRoute(artifactHref("review.v1 #/a", "compare", "rec-a", "rec-b")),
			),
		).toEqual({
			kind: "compare",
			subject: "review.v1 #/a",
			base: "rec-a",
			head: "rec-b",
		});
		expect(artifactRoute(parseRoute("#/artifacts/review.v1/rec-1"))).toEqual({
			kind: "revision",
			subject: "review.v1",
			revision: "rec-1",
		});
		expect(
			artifactRoute(parseRoute("#/artifacts/review.v1/compare/rec-1")).kind,
		).toBe("invalid");
	});

	it("matches titles, subjects and links along with format and context", () => {
		const filters = libraryFilters(
			"#/artifacts?q=RICH-previews&context=pinned&format=image&view=list",
		);
		expect(libraryFilters(libraryHref(filters))).toEqual(filters);
		for (const q of [
			"RICH-previews",
			"review draft",
			"review.v1",
			"delivery",
			"library",
		]) {
			expect(filterLibrary([entry], { ...filters, q })).toEqual([entry]);
		}
		expect(filterLibrary([entry], { ...filters, context: "unlinked" })).toEqual(
			[],
		);
		expect(filterLibrary([entry], { ...filters, format: "html" })).toEqual([]);
	});
});

describe("linked artifacts", () => {
	it("match the library context links of an idea or effort", () => {
		const linked = { ...entry, ideas: ["idea-a"], efforts: ["effort-a"] };
		expect(linkedArtifacts([linked], "idea", "idea-a")).toEqual([linked]);
		expect(linkedArtifacts([linked], "effort", "effort-a")).toEqual([linked]);
		expect(linkedArtifacts([linked], "idea", "effort-a")).toEqual([]);
		for (const kind of ["idea", "effort"] as const) {
			const filters = libraryFilters(
				`#/artifacts?context=${kind}&subject=${kind}-a`,
			);
			expect(libraryFilters(libraryHref(filters))).toEqual(filters);
			expect(filterLibrary([entry, linked], filters)).toEqual(
				linkedArtifacts([entry, linked], kind, `${kind}-a`),
			);
		}
	});
});

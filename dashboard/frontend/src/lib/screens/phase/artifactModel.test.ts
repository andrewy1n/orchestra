import { describe, expect, it } from "vitest";
import { artifactKind, artifactView, diagramFence } from "./artifactModel";

describe("artifact model", () => {
	it.each([
		["a/page.html", "html"],
		["a/page.htm", "html"],
		["a/PAGE.HTM", "html"],
		["notes.md", "markdown"],
		["flow.mmd", "diagram"],
		["data.json", "text"],
		["style.css", "text"],
		["a.txt", "text"],
	])("classifies %s as %s", (path, kind) => {
		expect(artifactKind(path)).toBe(kind);
	});

	it("builds an api url without a token", () => {
		const view = artifactView("e one", "p", "docs/x y.html");
		expect(view.url).toBe(
			"/api/artifact?effort=e%20one&phase=p&path=docs%2Fx%20y.html",
		);
		expect(view.url).not.toContain("token");
		expect(view.name).toBe("x y.html");
	});

	it("wraps diagram source in a mermaid fence", () => {
		expect(diagramFence("graph TD\nA-->B\n")).toBe(
			"```mermaid\ngraph TD\nA-->B\n```",
		);
	});
});

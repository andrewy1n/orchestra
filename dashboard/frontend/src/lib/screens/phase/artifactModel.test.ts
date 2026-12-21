import { describe, expect, it } from "vitest";
import { artifactView } from "./artifactModel";

describe("artifact model", () => {
	it.each([
		["a/page.html", "html"],
		["a/PAGE.HTM", "html"],
		["notes.md", "markdown"],
		["flow.mmd", "mermaid"],
		["data.json", "json"],
		["style.css", "text"],
		["a.txt", "text"],
		["drawing.svg", "svg"],
		["photo.png", "png"],
		["a/photo.JPG", "jpeg"],
		["photo.webp", "webp"],
	])("classifies %s as %s", (path, format) => {
		expect(artifactView("e", "p", path).format).toBe(format);
	});

	it("recovers the pinned revision id and retains the phase endpoint", () => {
		const id = "rec-01234567-0123-4567-89ab-0123456789ab";
		const path = `${id}.html`;
		const view = artifactView("e one", "p", path);
		expect(view.url).toBe(`/api/artifact?effort=e%20one&phase=p&path=${path}`);
		expect(view.id).toBe(id);
		expect(view.title).toBe(path);
		expect(artifactView("e", "p", `${id}.pdf`).format).toBe("pdf");
	});
});

import { describe, expect, it } from "vitest";
import { blueprint } from "../../../testing/phaseFixture";
import { diagramFence } from "./artifactModel";
import {
	contractModel,
	dedent,
	mermaidSources,
	pinRows,
	requirementPill,
} from "./contractModel";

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

	it("treats not-started like a null status and throws on an unknown one", () => {
		expect(requirementPill("not-started").label).toBe("not started");
		expect(() => requirementPill("odd")).toThrow(
			"Unknown requirement status: odd",
		);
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
		expect(model.pinnedDiagrams.map((a) => a.path)).toEqual(["x/flow.mmd"]);
	});

	it("lists contract diagrams and skips those drawn in requirement text", () => {
		const inline = "flowchart LR\n  a --> b";
		const model = contractModel(
			blueprint({
				diagrams: [inline, "sequenceDiagram\n  A->>B: hi"],
				requirements: [
					{
						id: "R1",
						text: `One\n${diagramFence(inline)}`,
						proof_intent: "",
						status: null,
						work_items: [],
					},
				],
			}),
			"e",
			"p",
		);
		expect(model.diagrams).toEqual(["sequenceDiagram\n  A->>B: hi"]);
	});

	it("extracts mermaid sources from fenced blocks only", () => {
		const text = `x\n${diagramFence("graph TD\n  a --> b")}\n\`\`\`js\nno\n\`\`\``;
		expect(mermaidSources(text)).toEqual(["graph TD\n  a --> b"]);
	});
});

describe("dedent", () => {
	it("removes the common leading whitespace", () => {
		expect(dedent("  a\n    b\n  c")).toBe("a\n  b\nc");
	});

	it("uses the longest common prefix with mixed indentation", () => {
		expect(dedent("\t a\n\t  b")).toBe("a\n b");
		expect(dedent("  a\n\tb")).toBe("  a\n\tb");
	});

	it("normalizes whitespace-only lines and ignores them for the margin", () => {
		expect(dedent("  a\n   \n  b\n")).toBe("a\n\nb\n");
	});
});

describe("indented diagram fences", () => {
	const dedented = "graph TD\n  A-->B";

	it("dedupes an indented fence against the backend dedented source", () => {
		const text =
			"R1: shape\n    ```mermaid\n    graph TD\n      A-->B\n    ```";
		const model = contractModel(
			blueprint({
				requirements: [
					{
						id: "R1",
						text,
						proof_intent: "",
						status: null,
						work_items: [],
					},
				],
				diagrams: [dedented, "graph LR\nX-->Y"],
			}),
			"e",
			"p",
		);
		expect(mermaidSources(text)).toEqual([dedented]);
		expect(model.diagrams).toEqual(["graph LR\nX-->Y"]);
	});

	it("dedents a fence with blank lines inside", () => {
		const text = "  ```mermaid\n  graph TD\n\n    A-->B\n  \n  ```";
		expect(mermaidSources(text)).toEqual(["graph TD\n\n  A-->B"]);
	});
});

describe("pin rows", () => {
	const pin = {
		revision: "rec-1",
		subject: "page.v1",
		title: "Page",
		format: "markdown" as const,
		latest_revision: "rec-3",
		latest_ordinal: 3,
	};

	it("links the exact revision and compares with the latest", () => {
		const [row] = pinRows([pin]);
		expect(row).toMatchObject({
			href: "#/artifacts/page.v1/rec-1",
			newer: true,
			latestOrdinal: 3,
			compareHref: "#/artifacts/page.v1/compare/rec-1/rec-3",
		});
	});

	it("does not mark the latest revision as newer", () => {
		const [row] = pinRows([
			{ ...pin, latest_revision: "rec-1", latest_ordinal: 1 },
		]);
		expect(row?.newer).toBe(false);
	});
});

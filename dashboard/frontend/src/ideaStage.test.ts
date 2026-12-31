import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { ideaHintStage, ideaLack } from "./ideaStage";

interface StageCase {
	problem: string;
	success: string;
	question: string;
	pins: boolean;
	status: string;
	stage: string;
}

const cases = JSON.parse(
	readFileSync(
		path.join(
			path.dirname(fileURLToPath(import.meta.url)),
			"../../../tests/composer/idea_stage_cases.json",
		),
		"utf8",
	),
) as StageCase[];

describe("idea form stage hint", () => {
	it("matches the shared stage cases for an open idea", () => {
		for (const item of cases) {
			expect(
				ideaHintStage({
					problem: item.problem,
					success: item.success,
					question: item.question,
					research: item.pins,
				}),
			).toBe(item.stage);
		}
	});

	it("names what a rough idea still needs", () => {
		expect(ideaLack({ problem: "", success: "" })).toBe(
			"Needs a problem and a success statement",
		);
		expect(ideaLack({ problem: "P", success: "" })).toBe(
			"Needs a success statement",
		);
		expect(ideaLack({ problem: "", success: "S" })).toBe("Needs a problem");
	});
});

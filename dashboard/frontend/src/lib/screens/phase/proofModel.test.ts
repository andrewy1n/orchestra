import { describe, expect, it } from "vitest";
import type { CheckRun } from "../../../api-types";
import {
	blueprint,
	progress,
	pullRequest,
} from "../../../testing/phaseFixture";
import { proofModel } from "./proofModel";

function run(result: string): CheckRun {
	return { result } as CheckRun;
}

describe("proof model", () => {
	it("shows head checks with pass and fail", () => {
		const model = proofModel(
			blueprint({
				checks_revision: "7102b44ffff",
				checks: [
					{ name: "test", run: run("pass") },
					{ name: "lint", run: run("fail") },
				],
			}),
			progress({ pull_request: pullRequest("open") }),
		);
		expect(model.heading).toBe("Checks at HEAD 7102b44");
		expect(model.empty).toBe(false);
		expect(model.checks.map((c) => c.label)).toEqual(["pass", "fail"]);
		expect(model.pr.label).toBe("Open #170");
	});

	it("is empty without checks or without a revision", () => {
		expect(proofModel(blueprint(), null).empty).toBe(true);
		expect(
			proofModel(blueprint({ checks_revision: "abc", checks: [] }), null).empty,
		).toBe(true);
		expect(
			proofModel(blueprint({ checks: [{ name: "t", run: run("pass") }] }), null)
				.empty,
		).toBe(true);
	});

	it("maps each canon check-run result explicitly", () => {
		const labels = ["pass", "fail", "blocked", "insufficient", "skip"].map(
			(result) =>
				proofModel(
					blueprint({
						checks_revision: "abcdef1",
						checks: [{ name: "t", run: run(result) }],
					}),
					null,
				).checks[0]?.label,
		);
		expect(labels).toEqual(["pass", "fail", "fail", "fail", "fail"]);
	});

	it.each(["passed", "ok", "success", "PASS", ""])(
		"throws on the unknown result %j",
		(result) => {
			expect(() =>
				proofModel(
					blueprint({
						checks_revision: "abcdef1",
						checks: [{ name: "t", run: run(result) }],
					}),
					null,
				),
			).toThrow(`Unknown check result: ${result}`);
		},
	);
});

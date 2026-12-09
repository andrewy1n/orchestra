import { describe, expect, it } from "vitest";
import type { CheckRun, ProofView } from "../../../api-types";
import {
	blueprint,
	progress,
	pullRequest,
} from "../../../testing/phaseFixture";
import { NO_PACKET, packetModel, proofModel } from "./proofModel";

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
		expect(labels).toEqual(["pass", "fail", "blocked", "insufficient", "skip"]);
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

	it("maps result tones", () => {
		const tones = ["pass", "fail", "skip", "blocked", "insufficient"].map(
			(result) =>
				proofModel(
					blueprint({
						checks_revision: "abcdef1",
						checks: [{ name: "t", run: run(result) }],
					}),
					null,
				).checks[0]?.tone,
		);
		expect(tones).toEqual(["ok", "failure", "neutral", "warn", "warn"]);
	});

	it("marks only pass as passed", () => {
		const model = proofModel(
			blueprint({
				checks_revision: "abcdef1",
				checks: [
					{ name: "a", run: run("pass") },
					{ name: "b", run: run("skip") },
				],
			}),
			null,
		);
		expect(model.checks.map((c) => c.passed)).toEqual([true, false]);
	});

	it("renders packet sections in order with kind, revision and base", () => {
		const proof: ProofView = {
			id: "p1",
			kind: "claims",
			revision: "abcdef1234567",
			base: "main",
			sections: [
				{ title: "Summary", body: "stored." },
				{ title: "Verified (Block)", body: "m" },
				{ title: "Diff", body: "```diff\n+a\n```" },
			],
		};
		const packet = proofModel(blueprint(), null, proof).packet;
		expect(packet?.heading).toBe("Proof Packet");
		expect(packet?.meta).toBe("claims · at abcdef1 · base main");
		expect(packet?.sections.map((s) => s.title)).toEqual([
			"Summary",
			"Verified (Block)",
			"Diff",
		]);
		expect(packet?.sections[2]?.body).toBe("```diff\n+a\n```");
	});

	it("omits the base when it is empty", () => {
		const packet = packetModel({
			id: "p",
			kind: "demo",
			revision: "abcdef1",
			base: "",
			sections: [],
		});
		expect(packet?.meta).toBe("demo · at abcdef1");
	});

	it("has no packet when proof is null", () => {
		expect(proofModel(blueprint(), null, null).packet).toBeNull();
		expect(packetModel(null)).toBeNull();
		expect(NO_PACKET).toBe("No proof packet yet.");
	});
});

import { describe, expect, it } from "vitest";
import type { CheckRun, ProofView } from "../../../api-types";
import { blueprint } from "../../../testing/phaseFixture";
import { NO_PACKET, packetModel, validateCheckResults } from "./proofModel";

function run(result: string): CheckRun {
	return { result } as CheckRun;
}

describe("proof model", () => {
	it("accepts each canon check-run result", () => {
		const checks = ["pass", "fail", "blocked", "insufficient", "skip"].map(
			(result) => ({ name: result, run: run(result) }),
		);
		expect(() => validateCheckResults(blueprint({ checks }))).not.toThrow();
	});

	it.each(["passed", "ok", "success", "PASS", ""])(
		"throws on the unknown result %j",
		(result) => {
			expect(() =>
				validateCheckResults(
					blueprint({ checks: [{ name: "t", run: run(result) }] }),
				),
			).toThrow(`Unknown check result: ${result}`);
		},
	);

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
		const packet = packetModel(proof);
		expect(packet?.heading).toBe("Proof Packet");
		expect(packet?.meta).toBe("claims, at abcdef1, base main");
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
		expect(packet?.meta).toBe("demo, at abcdef1");
	});

	it("has no packet when proof is null", () => {
		expect(packetModel(null)).toBeNull();
		expect(NO_PACKET).toBe("No proof packet yet.");
	});
});

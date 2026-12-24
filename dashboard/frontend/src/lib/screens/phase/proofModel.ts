import type { PhaseBlueprint, ProofView } from "../../../api-types";
import { shortRevision } from "./buildModel";

export interface PacketSection {
	title: string;
	body: string;
}

export interface PacketModel {
	heading: string;
	meta: string;
	sections: PacketSection[];
}

const CHECK_RESULTS: ReadonlySet<string> = new Set([
	"pass",
	"fail",
	"skip",
	"blocked",
	"insufficient",
]);

export function validateCheckResults(blueprint: PhaseBlueprint): void {
	for (const { run } of blueprint.checks) {
		if (!CHECK_RESULTS.has(run.result))
			throw new Error(`Unknown check result: ${run.result}`);
	}
}

export const NO_PACKET = "No proof packet yet.";

export function packetModel(proof: ProofView | null): PacketModel | null {
	if (!proof) return null;
	const revision = proof.revision ? shortRevision(proof.revision) : "";
	const parts = [proof.kind, revision && `at ${revision}`];
	if (proof.base) parts.push(`base ${proof.base}`);
	return {
		heading: "Proof Packet",
		meta: parts.filter(Boolean).join(", "),
		sections: proof.sections.map(({ title, body }) => ({ title, body })),
	};
}

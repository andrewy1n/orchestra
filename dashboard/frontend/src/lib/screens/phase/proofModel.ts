import type { PhaseBlueprint, Progress, ProofView } from "../../../api-types";
import { type PrBadge, prBadge } from "../../../phaseChrome";
import { shortRevision } from "./buildModel";

export interface CheckCell {
	name: string;
	passed: boolean;
	label: CheckResult;
	tone: CheckTone;
}

export type CheckResult = "pass" | "fail" | "skip" | "blocked" | "insufficient";
export type CheckTone = "ok" | "failure" | "neutral" | "warn";

export interface PacketSection {
	title: string;
	body: string;
}

export interface PacketModel {
	heading: string;
	meta: string;
	sections: PacketSection[];
}

export interface ProofModel {
	heading: string;
	checks: CheckCell[];
	empty: boolean;
	pr: PrBadge;
	packet: PacketModel | null;
}

export const NO_CHECKS = "No checks at HEAD yet.";

const RESULT_TONES: Readonly<Record<CheckResult, CheckTone>> = {
	pass: "ok",
	fail: "failure",
	skip: "neutral",
	blocked: "warn",
	insufficient: "warn",
};

function checkResult(result: string): CheckResult {
	if (!Object.hasOwn(RESULT_TONES, result))
		throw new Error(`Unknown check result: ${result}`);
	return result as CheckResult;
}

export const NO_PACKET = "No proof packet yet.";

export function packetModel(proof: ProofView | null): PacketModel | null {
	if (!proof) return null;
	const revision = proof.revision ? shortRevision(proof.revision) : "";
	const parts = [proof.kind, revision && `at ${revision}`];
	if (proof.base) parts.push(`base ${proof.base}`);
	return {
		heading: "Proof Packet",
		meta: parts.filter(Boolean).join(" · "),
		sections: proof.sections.map(({ title, body }) => ({ title, body })),
	};
}

export function proofModel(
	blueprint: PhaseBlueprint,
	progress: Progress | null,
	proof: ProofView | null = null,
): ProofModel {
	const revision = blueprint.checks_revision;
	const empty = !revision || blueprint.checks.length === 0;
	return {
		heading:
			empty || !revision
				? "Proof"
				: `Checks at HEAD ${shortRevision(revision)}`,
		checks: empty
			? []
			: blueprint.checks.map((check) => {
					const label = checkResult(check.run.result);
					return {
						name: check.name,
						passed: label === "pass",
						label,
						tone: RESULT_TONES[label],
					};
				}),
		empty,
		pr: prBadge(progress),
		packet: packetModel(proof),
	};
}

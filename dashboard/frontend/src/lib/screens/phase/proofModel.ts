import type { PhaseBlueprint, Progress } from "../../../api-types";
import { type PrBadge, prBadge } from "../../../phaseChrome";
import { shortRevision } from "./buildModel";

export interface CheckCell {
	name: string;
	passed: boolean;
	label: "pass" | "fail";
}

export interface ProofModel {
	heading: string;
	checks: CheckCell[];
	empty: boolean;
	pr: PrBadge;
}

export const NO_CHECKS = "No checks at HEAD yet.";

const RESULT_PASSED: Readonly<Record<string, boolean>> = {
	pass: true,
	fail: false,
	blocked: false,
	insufficient: false,
	skip: false,
};

function checkPassed(result: string): boolean {
	const passed = RESULT_PASSED[result];
	if (passed === undefined) throw new Error(`Unknown check result: ${result}`);
	return passed;
}

export function proofModel(
	blueprint: PhaseBlueprint,
	progress: Progress | null,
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
					const passed = checkPassed(check.run.result);
					return {
						name: check.name,
						passed,
						label: passed ? "pass" : "fail",
					};
				}),
		empty,
		pr: prBadge(progress),
	};
}

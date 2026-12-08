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

const PASSING: ReadonlySet<string> = new Set([
	"pass",
	"passed",
	"ok",
	"success",
]);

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
					const passed = PASSING.has(check.run.result.toLowerCase());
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

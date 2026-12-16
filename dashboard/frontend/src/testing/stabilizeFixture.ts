import type { HeadCheck, RepairRound } from "../api-types";

export function headCheck(
	name: string,
	result: string,
	run: Partial<HeadCheck["run"]> = {},
): HeadCheck {
	return {
		name,
		run: {
			id: `${name}-${result}`,
			evidence_kind: "",
			method: "check",
			recorded_at: "",
			result,
			revision: "",
			signed_by: "",
			...run,
		},
	};
}

export function repairRound(
	round: number,
	overrides: Partial<RepairRound> = {},
): RepairRound {
	return {
		round,
		outcome: "partial",
		base_revision: `base${round}0000000`,
		result_revision: `result${round}000000`,
		lanes: [],
		duration_s: 60,
		before: [],
		after: [],
		...overrides,
	};
}

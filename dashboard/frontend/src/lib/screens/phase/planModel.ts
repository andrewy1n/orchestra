import type { PhaseBlueprint } from "../../../api-types";

export const NO_PLAN = "No Implementation Plan recorded.";

export function planModel(blueprint: PhaseBlueprint): { body: string } {
	return { body: blueprint.implementation_plan.trim() || NO_PLAN };
}

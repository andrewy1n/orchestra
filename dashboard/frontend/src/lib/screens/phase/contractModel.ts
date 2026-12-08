import type { PhaseBlueprint } from "../../../api-types";
import { type ArtifactView, artifactView } from "./artifactModel";

export type PillTone = "ok" | "run" | "dim";

export interface RequirementRow {
	id: string;
	statusLabel: string;
	tone: PillTone;
	text: string;
	proof: string;
	tasks: string;
}

export interface ContractModel {
	requirements: RequirementRow[];
	nonGoals: string;
	diagrams: ArtifactView[];
	artifacts: ArtifactView[];
}

const NONE = "none";

export function requirementPill(status: string | null): {
	label: string;
	tone: PillTone;
} {
	switch (status) {
		case "proven":
			return { label: "proven", tone: "ok" };
		case "built":
			return { label: "built", tone: "run" };
		case "building":
			return { label: "building", tone: "dim" };
		default:
			return { label: "not started", tone: "dim" };
	}
}

export function contractModel(
	blueprint: PhaseBlueprint,
	effort: string,
	phase: string,
): ContractModel {
	const artifacts = blueprint.artifacts.map((path) =>
		artifactView(effort, phase, path),
	);
	return {
		requirements: blueprint.requirements.map((req) => {
			const pill = requirementPill(req.status);
			return {
				id: req.id,
				statusLabel: pill.label,
				tone: pill.tone,
				text: req.text,
				proof: req.proof_intent || NONE,
				tasks: req.work_items.join(", ") || NONE,
			};
		}),
		nonGoals: blueprint.non_goals,
		diagrams: artifacts.filter((item) => item.kind === "diagram"),
		artifacts,
	};
}

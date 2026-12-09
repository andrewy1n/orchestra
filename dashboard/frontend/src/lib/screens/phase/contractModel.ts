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
	diagrams: string[];
	pinnedDiagrams: ArtifactView[];
	artifacts: ArtifactView[];
}

const NONE = "none";
const MERMAID_FENCE = /^[ \t]*```mermaid[ \t]*\n([\s\S]*?)^[ \t]*```[ \t]*$/gm;

export function mermaidSources(text: string): string[] {
	return [...text.matchAll(MERMAID_FENCE)].map((match) =>
		(match[1] ?? "").trimEnd(),
	);
}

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
	const inline = new Set(
		blueprint.requirements.flatMap((req) => mermaidSources(req.text)),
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
		diagrams: blueprint.diagrams.filter((source) => !inline.has(source)),
		pinnedDiagrams: artifacts.filter((item) => item.kind === "diagram"),
		artifacts,
	};
}

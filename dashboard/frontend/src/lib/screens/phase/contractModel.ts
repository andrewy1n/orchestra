import type { BlueprintArtifactPin, PhaseBlueprint } from "../../../api-types";
import { artifactHref } from "../../../router";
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

export interface PinRow {
	revision: string;
	title: string;
	format: string;
	href: string;
	newer: boolean;
	latestOrdinal: number | null;
	compareHref: string;
}

export function pinRows(
	pins: BlueprintArtifactPin[],
	revisionCounts: ReadonlyMap<string, number>,
): PinRow[] {
	return pins.map((pin) => ({
		revision: pin.revision,
		title: pin.title,
		format: pin.format,
		href: artifactHref(pin.subject, pin.revision),
		newer: pin.latest_revision !== pin.revision,
		latestOrdinal: revisionCounts.get(pin.subject) ?? null,
		compareHref: artifactHref(
			pin.subject,
			"compare",
			pin.revision,
			pin.latest_revision,
		),
	}));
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

export function dedent(text: string): string {
	const lines = text.replace(/^[ \t]+$/gm, "").split("\n");
	let margin: string | null = null;
	for (const line of lines) {
		if (line === "") continue;
		const indent = /^[ \t]*/.exec(line)?.[0] ?? "";
		if (margin === null) {
			margin = indent;
			continue;
		}
		let shared = 0;
		while (
			shared < margin.length &&
			shared < indent.length &&
			margin[shared] === indent[shared]
		)
			shared += 1;
		margin = margin.slice(0, shared);
	}
	if (!margin) return lines.join("\n");
	const cut = margin.length;
	return lines.map((line) => (line === "" ? line : line.slice(cut))).join("\n");
}

export function mermaidSources(text: string): string[] {
	return [...text.matchAll(MERMAID_FENCE)].map((match) =>
		dedent(match[1] ?? "").replace(/\n+$/, ""),
	);
}

export function requirementPill(status: string | null): {
	label: string;
	tone: PillTone;
} {
	switch (status) {
		case null:
		case "not-started":
			return { label: "not started", tone: "dim" };
		case "proven":
			return { label: "proven", tone: "ok" };
		case "built":
			return { label: "built", tone: "run" };
		case "building":
			return { label: "building", tone: "dim" };
		default:
			throw new Error(`Unknown requirement status: ${status}`);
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

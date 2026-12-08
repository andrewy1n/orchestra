import type { PhaseBlueprint, TaskRow } from "../../../api-types";

export type CardTone = "done" | "running" | "waiting" | "failed";

export interface WorkCard {
	subject: string;
	title: string;
	statusLabel: string;
	tone: CardTone;
}

export interface WaveColumn {
	label: string;
	cards: WorkCard[];
}

export interface RepairColumn {
	label: string;
	outcome: string;
	revisions: string;
	tone: CardTone;
}

export interface BuildModel {
	waves: WaveColumn[];
	repairs: RepairColumn[];
}

export const UNSCHEDULED = "Unscheduled";

export function shortRevision(revision: string): string {
	return revision.slice(0, 7);
}

export function taskTone(status: string | undefined): CardTone {
	if (status === "done") return "done";
	if (status === "running") return "running";
	return "waiting";
}

function revisions(base: string, result: string): string {
	if (!base && !result) return "";
	return `${shortRevision(base) || "?"} → ${shortRevision(result) || "?"}`;
}

export function buildModel(
	blueprint: PhaseBlueprint,
	tasks: TaskRow[],
): BuildModel {
	const bySubject = new Map(tasks.map((task) => [task.subject, task]));
	return {
		waves: blueprint.waves.map((wave) => ({
			label: wave.wave === null ? UNSCHEDULED : `Wave ${wave.wave}`,
			cards: wave.work_items.map((subject) => {
				const task = bySubject.get(subject);
				const tone = taskTone(task?.status);
				return {
					subject,
					title: task?.title || subject,
					statusLabel: tone,
					tone,
				};
			}),
		})),
		repairs: blueprint.repair_rounds.map((round) => ({
			label: `Repair ${round.round}`,
			outcome: round.outcome,
			revisions: revisions(round.base_revision, round.result_revision),
			tone: round.outcome === "stalled" ? "failed" : "done",
		})),
	};
}

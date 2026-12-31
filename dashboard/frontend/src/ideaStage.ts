export type IdeaHintStage = "ready" | "research" | "rough";

export interface IdeaHintFields {
	problem: string;
	success: string;
	question: string;
	research?: boolean;
}

const TITLES: Record<IdeaHintStage, string> = {
	ready: "Ready to promote",
	research: "Needs research",
	rough: "Rough",
};

/** The group a form would put the idea in, before a save. The API stage is the source after a save. */
export function ideaHintStage(fields: IdeaHintFields): IdeaHintStage {
	if (fields.question.trim() && !fields.research) return "research";
	if (fields.problem.trim() && fields.success.trim()) return "ready";
	return "rough";
}

export function ideaHintTitle(stage: IdeaHintStage): string {
	return TITLES[stage];
}

export function ideaLack(
	fields: Pick<IdeaHintFields, "problem" | "success">,
): string {
	const problem = fields.problem.trim();
	const success = fields.success.trim();
	if (!problem && !success) return "Needs a problem and a success statement";
	if (!success) return "Needs a success statement";
	return "Needs a problem";
}

export function ideaHintLine(fields: IdeaHintFields): string {
	const stage = ideaHintStage(fields);
	if (stage === "rough") return ideaLack(fields);
	if (stage === "ready") return "You can plan it now";
	return "An agent answers the question";
}

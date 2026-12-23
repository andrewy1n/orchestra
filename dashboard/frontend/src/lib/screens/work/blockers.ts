import { humanizeBlocker } from "../phase/blockerSummary";

export interface Reason {
	text: string;
	items: string[];
}

const WORK_ITEMS_RE = /^missing work-items-done: work-items not done: (.+)$/;
const REQUIREMENT_RE = /^missing req:[^:]+:/;
const CHECK_RE = /^missing check-at-head:([^:]+):\s*(.*)$/;
const TASK_REASON_RE = /^task '([^']+)' is not done$/;

function count(n: number, one: string, many: string): string {
	return `${n} ${n === 1 ? one : many}`;
}

export function plainReasons(
	raw: readonly string[],
	titles: ReadonlyMap<string, string>,
): Reason[] {
	const reasons: Reason[] = [];
	let requirements = 0;
	for (const line of raw) {
		const tasks = WORK_ITEMS_RE.exec(line)?.[1]?.split(", ");
		const check = CHECK_RE.exec(line);
		if (tasks) {
			reasons.push({
				text: `${count(tasks.length, "task is", "tasks are")} not done`,
				items: tasks.map((name) => titles.get(name) ?? name),
			});
		} else if (REQUIREMENT_RE.test(line)) {
			requirements += 1;
		} else if (check) {
			const [, name, detail = ""] = check;
			const failure = detail ? `: ${detail}` : "";
			reasons.push({
				text: /^no .*check-run/.test(detail)
					? `The ${name} check has not run on the latest commit`
					: `The ${name} check does not pass${failure}`,
				items: [],
			});
		} else if (line.startsWith("missing reviewer-pass-at-head")) {
			reasons.push({ text: "The code review has not passed yet", items: [] });
		} else {
			reasons.push({ text: stageNote(line, titles), items: [] });
		}
	}
	if (requirements) {
		reasons.push({
			text: `${count(requirements, "requirement is", "requirements are")} not verified yet`,
			items: [],
		});
	}
	return reasons;
}

export function stageNote(
	reason: string,
	titles: ReadonlyMap<string, string>,
): string {
	const task = TASK_REASON_RE.exec(reason)?.[1];
	if (task) return `Waiting for: ${titles.get(task) ?? task}`;
	if (reason === "ready-to-close") return "Ready to close.";
	return humanizeBlocker(reason);
}

/**
 * Turn detail API payloads into fields the overlay can render as UI
 * (not JSON dumps).
 */

import { areaHref } from "./detail";
import { ideaDetail, ideaTitle } from "./ideas";

export type DetailKind = "task" | "record" | "backlog";

export interface DetailSection {
	title: string;
	body: string;
}

export interface DetailChip {
	label: string;
	tone?: "ok" | "warn" | "accent" | "";
	href?: string;
}

export interface DetailLink {
	label: string;
	value: string;
}

export interface DetailViewModel {
	who: string;
	subject: string;
	ctx: string;
	chips: DetailChip[];
	sections: DetailSection[];
	/** Flattened text for [data-detail-payload] acceptance probes. */
	probe: string;
}

function obj(value: unknown): Record<string, unknown> {
	return value && typeof value === "object" && !Array.isArray(value)
		? (value as Record<string, unknown>)
		: {};
}

function str(value: unknown): string {
	return value == null ? "" : String(value);
}

function sentenceCase(text: string): string {
	return text.charAt(0).toUpperCase() + text.slice(1);
}

/** "tuner:investigation-observation" reads as "Investigation observation". */
export function recordTypeLabel(type: string): string {
	return sentenceCase((type.split(":").at(-1) ?? type).replaceAll("-", " "));
}

function lines(...parts: unknown[]): string {
	return parts
		.map((part) => (part == null ? "" : String(part)))
		.filter((part) => part.trim().length > 0)
		.join("\n");
}

/** Human label for a dependency that may be a string or a record. */
function refText(value: unknown): string {
	if (value && typeof value === "object") {
		const item = obj(value);
		return str(item.title) || str(item.subject) || str(item.id) || "";
	}
	return str(value);
}

function taskDetail(payload: unknown): DetailViewModel {
	const detail = obj(obj(payload).detail);
	const title = str(detail.title) || str(detail.subject) || "task";
	const subject = str(detail.subject);
	const status = str(detail.status);
	const rawDescription = str(detail.description) || str(detail.body);
	const description = rawDescription.replace(
		/^#{1,3}\s+Description\s*\n+/i,
		"",
	);
	const chips: DetailChip[] = [];
	if (status) {
		chips.push({
			label: sentenceCase(status),
			tone: status === "done" ? "ok" : status === "running" ? "accent" : "",
		});
	}
	if (detail.phase) chips.push({ label: str(detail.phase) });
	if (detail.wave != null) chips.push({ label: `Wave ${detail.wave}` });
	if (detail.size) chips.push({ label: str(detail.size) });
	if (detail.estimate_minutes != null) {
		chips.push({ label: `${detail.estimate_minutes} min` });
	}
	if (detail.executor) chips.push({ label: str(detail.executor) });

	const sections: DetailSection[] = [];
	if (description) sections.push({ title: "Description", body: description });
	const deps = Array.isArray(detail.depends_on) ? detail.depends_on : [];
	const blocks = Array.isArray(detail.blocks) ? detail.blocks : [];
	const reqs = Array.isArray(detail.requirements) ? detail.requirements : [];
	const links = [
		...deps.map((dep) => `- **Depends on:** ${refText(dep)}`),
		...blocks.map((dep) => `- **Blocks:** ${refText(dep)}`),
		...reqs.map((req) => `- **Requirement:** ${refText(req)}`),
	];
	if (links.length) sections.push({ title: "Links", body: links.join("\n") });

	return {
		who: title,
		subject,
		ctx: [str(detail.effort), str(detail.phase)].filter(Boolean).join(", "),
		chips,
		sections: sections.length ? sections : [{ title: "Task", body: title }],
		probe: lines(title, subject, status, description, ...links),
	};
}

function recordDetail(payload: unknown): DetailViewModel {
	const record = obj(obj(payload).record);
	const typeName = str(record.record_type);
	const subject = str(record.subject);
	const body = str(record.body);
	return {
		who: subject || typeName || "record",
		subject,
		ctx: typeName ? recordTypeLabel(typeName) : "",
		chips: [],
		sections: [{ title: "", body: body || subject }],
		probe: lines(typeName, subject, body),
	};
}

function backlogDetail(payload: unknown): DetailViewModel {
	const item = obj(obj(payload).item);
	const subject = str(item.subject);
	const text = str(item.text);
	const status = str(item.status);
	const source = str(item.source);
	const kind = str(item.kind);
	const area = str(item.area);
	const state = str(item.state);
	const labels = (item.labels as unknown[]).map(str);
	const detail = ideaDetail(text, str(item.body));
	return {
		who: ideaTitle(text) || subject || "Idea",
		subject,
		ctx: [status && `${sentenceCase(status)} idea`, source && `from ${source}`]
			.filter(Boolean)
			.join(", "),
		chips: [
			...(kind ? [{ label: sentenceCase(kind) }] : []),
			...labels.map((label) => ({ label })),
			...(area ? [{ label: area, href: areaHref(area) }] : []),
		],
		sections: detail ? [{ title: "", body: detail }] : [],
		probe: lines(
			subject,
			text,
			status,
			`"status": "${status}"`,
			source,
			kind,
			labels.join(" "),
			area,
			state,
		),
	};
}

export function detailView(
	kind: DetailKind,
	payload: unknown,
): DetailViewModel {
	if (kind === "task") return taskDetail(payload);
	if (kind === "record") return recordDetail(payload);
	return backlogDetail(payload);
}

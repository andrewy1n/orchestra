import { splitSentence } from "./lib/screens/phase/sentences";
import type { Route } from "./router";

export function ideaKind(kind: string): string {
	return kind || "unclassified";
}

export function readIdeaFilters(route: Route): {
	area: string | null;
	kind: string | null;
} {
	const params = new URLSearchParams(route.raw.split("?", 2)[1] ?? "");
	const kind = params.get("kind");
	return { area: params.get("area"), kind: kind ? ideaKind(kind) : null };
}

export function ideasHref(
	area: string | null,
	kind: string | null = null,
): string {
	const params = new URLSearchParams();
	if (area !== null) params.set("area", area);
	if (kind) params.set("kind", kind);
	const query = params.toString();
	return query ? `#/ideas?${query}` : "#/ideas";
}

export function ideaTitle(text: string): string {
	return splitSentence(text).head;
}

/** The body without its heading and without the sentence that titles the idea. */
export function ideaDetail(text: string, body: string): string {
	const { head, rest } = splitSentence(text);
	const content = body.replace(/^\s*# .*\n?/, "").trim();
	const detail = content.startsWith(head)
		? content.slice(head.length).trim()
		: content;
	return detail || rest;
}

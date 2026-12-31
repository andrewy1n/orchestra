import { splitSentence } from "./lib/screens/phase/sentences";
import type { Route } from "./router";

export function readIdeaFilters(route: Route): { area: string | null } {
	const params = new URLSearchParams(route.raw.split("?", 2)[1] ?? "");
	return { area: params.get("area") };
}

export function ideasHref(area: string | null): string {
	return area === null ? "#/ideas" : `#/ideas?${new URLSearchParams({ area })}`;
}

/** The page of one idea. A subject or the id of any version of the record both work. */
export function ideaHref(subject: string): string {
	return `#/ideas/${encodeURIComponent(subject)}`;
}

export function ideaTitle(text: string): string {
	return splitSentence(text).head;
}

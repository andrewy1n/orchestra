import type { Route } from "./router";

export type IdeaKind = "deliver" | "evaluate" | "repair" | "unclassified";

export function ideaKind(kind: string): IdeaKind {
	return kind === "deliver" || kind === "evaluate" || kind === "repair"
		? kind
		: "unclassified";
}

export function readIdeaFilters(route: Route): {
	area: string | null;
	kind: IdeaKind | null;
} {
	const params = new URLSearchParams(route.raw.split("?", 2)[1] ?? "");
	const kind = params.get("kind");
	return { area: params.get("area"), kind: kind ? ideaKind(kind) : null };
}

export function ideasHref(
	area: string | null,
	kind: IdeaKind | null = null,
): string {
	const params = new URLSearchParams();
	if (area !== null) params.set("area", area);
	if (kind) params.set("kind", kind);
	const query = params.toString();
	return query ? `#/ideas?${query}` : "#/ideas";
}

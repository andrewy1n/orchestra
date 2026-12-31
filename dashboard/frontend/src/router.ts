/**
 * Hash routing.
 *
 * The dashboard is a single page: routes live after the `#` so the FastAPI
 * server only ever has to serve one document. Each screen is a shell for now;
 * later tasks fill them in against the `/api` JSON.
 */

export type RouteName =
	| "home"
	| "runs"
	| "shipped"
	| "areas"
	| "ideas"
	| "repairs"
	| "artifacts"
	| "task"
	| "phase"
	| "record"
	| "picker"
	| "milestone"
	| "area"
	| "effort";

export interface Route {
	/** First path segment, or `home` when the hash is empty. */
	name: RouteName;
	/** Every path segment, decoded. */
	parts: string[];
	/** Raw hash without the leading `#`. */
	raw: string;
}

const NAMES: ReadonlySet<string> = new Set<RouteName>([
	"home",
	"runs",
	"shipped",
	"areas",
	"ideas",
	"repairs",
	"artifacts",
	"task",
	"phase",
	"record",
	"picker",
	"milestone",
	"area",
	"effort",
]);

/** Parse a `location.hash` value into a route. */
export function parseRoute(hash: string): Route {
	const raw = hash.replace(/^#/, "").replace(/^\/+/, "");
	const path = raw.split("?", 1)[0] ?? "";
	const parts = path
		.split("/")
		.filter((part) => part.length > 0)
		.map((part) => {
			try {
				return decodeURIComponent(part);
			} catch {
				return part;
			}
		});
	const first = parts[0] ?? "home";
	if (first === "architecture")
		return { name: "areas", parts: ["areas"], raw: "areas" };
	if (first === "requirement" && parts.length >= 3) {
		const raw = `phase/${parts.slice(1, 3).map(encodeURIComponent).join("/")}`;
		return { name: "phase", parts: ["phase", ...parts.slice(1, 3)], raw };
	}
	if (first === "backlog" && parts.length >= 3 && parts[2]) {
		const id = parts[2];
		return {
			name: "ideas",
			parts: ["ideas", id],
			raw: `ideas/${encodeURIComponent(id)}`,
		};
	}
	const name = (NAMES.has(first) ? first : "home") as RouteName;
	return { name, parts, raw };
}

/** The route for the current browser location. */
export function currentRoute(): Route {
	if (typeof window === "undefined")
		return { name: "home", parts: [], raw: "" };
	const hash = window.location.hash;
	const route = parseRoute(hash);
	if (route.raw !== hash.replace(/^#/, "").replace(/^\/+/, "")) {
		window.history.replaceState(window.history.state, "", `#/${route.raw}`);
	}
	return route;
}

/** Subject of an `#/area/<subject>` route, or an empty string. */
export function areaSubject(route: Route): string {
	return route.name === "area" ? (route.parts[1] ?? "") : "";
}

/** Effort name of an effort or milestone route, or an empty string. */
export function effortName(route: Route): string {
	return route.name === "effort" || route.name === "milestone"
		? (route.parts[1] ?? "")
		: "";
}

export type ArtifactRoute =
	| { kind: "library" }
	| { kind: "revision"; subject: string; revision?: string }
	| { kind: "compare"; subject: string; base: string; head: string }
	| { kind: "invalid"; path: string };

export function artifactRoute(route: Route): ArtifactRoute {
	const [, subject, revision, base, head] = route.parts;
	if (route.parts.length === 1) return { kind: "library" };
	if (subject && route.parts.length <= 3)
		return { kind: "revision", subject, revision };
	if (
		subject &&
		revision === "compare" &&
		base &&
		head &&
		route.parts.length === 5
	)
		return { kind: "compare", subject, base, head };
	return { kind: "invalid", path: route.raw };
}

export function artifactHref(...parts: string[]): string {
	return ["#/artifacts", ...parts.map(encodeURIComponent)].join("/");
}

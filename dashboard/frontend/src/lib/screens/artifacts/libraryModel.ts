import type {
	ArtifactHistoryRevision,
	ArtifactLibraryEntry,
} from "../../../api-types";

export const formatLabels = {
	html: "HTML",
	markdown: "Markdown",
	mermaid: "Mermaid",
	image: "Image",
	json: "JSON",
	text: "Text",
};

export const contextLabels = {
	effort: "Effort",
	phase: "Phase",
	idea: "Idea",
	pinned: "Pinned by a contract",
	unlinked: "Unlinked",
};

export function libraryFilters(raw: string) {
	const query = new URLSearchParams(raw.split("?")[1]);
	return {
		q: query.get("q") ?? "",
		format: query.get("format") ?? "",
		context: query.get("context") ?? "",
		contextSubject: query.get("subject") ?? "",
		view: query.get("view") === "list" ? "list" : "gallery",
	};
}

export function libraryHref(
	filters: ReturnType<typeof libraryFilters>,
): string {
	const params = new URLSearchParams();
	for (const [key, value] of Object.entries(filters)) {
		if (value && !(key === "view" && value === "gallery"))
			params.set(key === "contextSubject" ? "subject" : key, value);
	}
	return params.size ? `#/artifacts?${params}` : "#/artifacts";
}

export function filterLibrary(
	entries: ArtifactLibraryEntry[],
	{ q, format, context, contextSubject }: ReturnType<typeof libraryFilters>,
): ArtifactLibraryEntry[] {
	const search = q.trim().toLowerCase();
	return entries.filter(
		({ subject, latest, efforts, phases, ideas, pinned_by }) => {
			const image = ["svg", "png", "jpeg", "webp"].includes(latest.format);
			if (format && format !== latest.format && !(format === "image" && image))
				return false;
			const links = {
				effort: efforts,
				phase: phases,
				idea: ideas,
				pinned: pinned_by.map((pin) => pin.phase),
			};
			const linked = Object.values(links).flat();
			if (context === "unlinked" && linked.length) return false;
			const selected = Object.entries(links).find(([key]) => key === context);
			if (selected && !matchesContext(selected[1], contextSubject || undefined))
				return false;
			return [
				subject,
				latest.title,
				...linked,
				...pinned_by.map((pin) => pin.effort),
			].some((value) => value.toLowerCase().includes(search));
		},
	);
}

function matchesContext(links: string[], subject?: string): boolean {
	return subject === undefined ? links.length > 0 : links.includes(subject);
}

export function linkedArtifacts(
	entries: ArtifactLibraryEntry[],
	kind: "effort" | "idea",
	name: string,
): ArtifactLibraryEntry[] {
	return entries.filter((entry) =>
		matchesContext(kind === "idea" ? entry.ideas : entry.efforts, name),
	);
}

export function revisionLabel(entry: ArtifactHistoryRevision): string {
	return [
		`r${entry.ordinal}`,
		recordedDate(entry.summary.recorded_at),
		entry.latest && "latest",
		entry.pinned_by.length > 0 && "pinned",
	]
		.filter(Boolean)
		.join(", ");
}

const dates = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });
export function recordedDate(value: string): string {
	const date = new Date(value);
	return Number.isNaN(date.getTime()) ? value : dates.format(date);
}

/** Says which entry is which when several entries share a title. */
export function sharedTitleContext(
	entries: ArtifactLibraryEntry[],
): Map<string, string> {
	const byTitle = new Map<string, ArtifactLibraryEntry[]>();
	for (const entry of entries)
		byTitle.set(entry.latest.title, [
			...(byTitle.get(entry.latest.title) ?? []),
			entry,
		]);
	const contexts = new Map<string, string>();
	for (const [title, group] of byTitle) {
		if (group.length < 2) continue;
		const names = group.map((entry) =>
			entry.subject.replace(/\.[a-z]+$/, "").split("-"),
		);
		let start = 0;
		while (
			names.every(
				(name) =>
					name[start] !== undefined && name[start] === names[0]?.[start],
			)
		)
			start++;
		const tail = title.toLowerCase();
		for (const [index, entry] of group.entries()) {
			const linked = [
				...entry.phases,
				...entry.pinned_by.map((pin) => pin.phase),
				...entry.efforts,
				...entry.ideas,
			][0];
			const rest = names[index]?.slice(start).join("-") ?? "";
			const own = rest.toLowerCase().endsWith(`-${tail}`)
				? rest.slice(0, -tail.length - 1)
				: rest;
			contexts.set(entry.subject, linked ?? own.replaceAll("-", " "));
		}
	}
	return contexts;
}

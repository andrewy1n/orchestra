import { getJson } from "../../api";
import type { IdeasResponse } from "../../api-types";
import { polling } from "./polling.svelte";
import { navigation } from "./route.svelte";

class IdeasState {
	data = $state<IdeasResponse | null>(null);
	error = $state("");

	reset(): void {
		this.data = null;
		this.error = "";
	}
}

export const ideas = new IdeasState();

function isIdeas(data: unknown): data is IdeasResponse {
	return (
		typeof data === "object" &&
		data !== null &&
		"areas" in data &&
		Array.isArray(data.areas) &&
		"groups" in data &&
		Array.isArray(data.groups)
	);
}

export async function reloadIdeas(): Promise<void> {
	try {
		const data = await getJson<IdeasResponse>("ideas");
		ideas.data = isIdeas(data) ? data : null;
		ideas.error = ideas.data ? "" : "Unexpected Ideas response.";
	} catch (error: unknown) {
		ideas.data = null;
		ideas.error = error instanceof Error ? error.message : String(error);
	}
}

export function bindIdeas(): void {
	ideas.reset();
	const active = $derived(
		navigation.route.name === "ideas" && !navigation.route.parts[1],
	);
	$effect(() => {
		if (!active) return;
		polling.generation;
		let cancelled = false;
		void getJson<IdeasResponse>("ideas")
			.then((data) => {
				if (cancelled) return;
				ideas.data = isIdeas(data) ? data : null;
				ideas.error = ideas.data ? "" : "Unexpected Ideas response.";
			})
			.catch((error: unknown) => {
				if (cancelled) return;
				ideas.data = null;
				ideas.error = error instanceof Error ? error.message : String(error);
			});
		return () => {
			cancelled = true;
		};
	});
}

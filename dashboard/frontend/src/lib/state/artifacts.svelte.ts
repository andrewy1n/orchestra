import { apiUrl, getJson } from "../../api";
import type {
	ArtifactCompareResponse,
	ArtifactHistoryResponse,
	ArtifactLibraryResponse,
	ArtifactRevisionSummary,
} from "../../api-types";
import { artifactRoute } from "../../router";
import { message } from "../screens/artifacts/content";
import type { PreviewArtifact } from "../screens/artifacts/formats";
import { polling } from "./polling.svelte";
import { navigation } from "./route.svelte";

function query(path: string, params: Record<string, string>): string {
	return `${path}?${new URLSearchParams(params)}`;
}

export function artifactPreview(
	summary: ArtifactRevisionSummary,
): PreviewArtifact {
	return {
		id: summary.id,
		title: summary.title,
		format: summary.format,
		url: apiUrl(query("artifacts/content", { revision: summary.id })),
	};
}

function load<T>(pathForRoute: () => string | null) {
	const path = $derived(pathForRoute());
	let result = $state<{ path: string; data?: T; error?: string }>();
	$effect(() => {
		if (!path) return;
		polling.generation;
		const request = new AbortController();
		void getJson<T>(path, { signal: request.signal }).then(
			(data) => {
				if (!request.signal.aborted) result = { path, data };
			},
			(error: unknown) => {
				if (!request.signal.aborted) result = { path, error: message(error) };
			},
		);
		return () => request.abort();
	});
	return {
		get data(): T | undefined {
			return result?.path === path ? result?.data : undefined;
		},
		get error(): string | undefined {
			return result?.path === path ? result?.error : undefined;
		},
	};
}

export function artifactLibrary(enabled: () => boolean = () => true) {
	return load<ArtifactLibraryResponse>(() => (enabled() ? "artifacts" : null));
}

export function bindArtifacts() {
	const route = $derived(artifactRoute(navigation.route));
	return {
		get route() {
			return route;
		},
		library: load<ArtifactLibraryResponse>(() =>
			route.kind === "library" ? "artifacts" : null,
		),
		history: load<ArtifactHistoryResponse>(() =>
			route.kind === "revision" || route.kind === "compare"
				? query("artifacts/history", { subject: route.subject })
				: null,
		),
		comparison: load<ArtifactCompareResponse>(() =>
			route.kind === "compare"
				? query("artifacts/compare", { base: route.base, head: route.head })
				: null,
		),
	};
}

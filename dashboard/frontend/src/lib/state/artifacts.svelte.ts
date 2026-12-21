import { ApiError, apiUrl, getJson } from "../../api";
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

type Check<T> = (value: unknown) => value is T;

function isLibrary(value: unknown): value is ArtifactLibraryResponse {
	return Array.isArray(value);
}

function load<T>(pathForRoute: () => string | null, check?: Check<T>) {
	const path = $derived(pathForRoute());
	let result = $state<{
		path: string;
		data?: T;
		error?: string;
		status?: number;
	}>();
	$effect(() => {
		if (!path) return;
		polling.generation;
		const request = new AbortController();
		void getJson<T>(path, { signal: request.signal }).then(
			(data) => {
				if (request.signal.aborted) return;
				result =
					check && !check(data)
						? {
								path,
								error: `GET ${path} returned an unexpected response shape`,
							}
						: { path, data };
			},
			(error: unknown) => {
				if (!request.signal.aborted)
					result = {
						path,
						error: message(error),
						status: error instanceof ApiError ? error.status : undefined,
					};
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
		get missing(): boolean {
			return result?.path === path && result?.status === 404;
		},
	};
}

export function artifactLibrary(enabled: () => boolean = () => true) {
	return load<ArtifactLibraryResponse>(
		() => (enabled() ? "artifacts" : null),
		isLibrary,
	);
}

export function bindArtifacts() {
	const route = $derived(artifactRoute(navigation.route));
	return {
		get route() {
			return route;
		},
		library: load<ArtifactLibraryResponse>(
			() => (route.kind === "library" ? "artifacts" : null),
			isLibrary,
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

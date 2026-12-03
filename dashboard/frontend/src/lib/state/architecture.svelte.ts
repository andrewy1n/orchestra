import { getJson } from "../../api";
import type { ArchitectureResponse } from "../../api-types";
import { architectureScope } from "../../router";
import { polling } from "./polling.svelte";
import { navigation } from "./route.svelte";

class ArchitectureState {
	view = $state<ArchitectureResponse | null>(null);
	error = $state("");

	reset() {
		this.view = null;
		this.error = "";
	}
}

export const architecture = new ArchitectureState();

const SCOPES: ReadonlySet<string> = new Set(["area", "component", "interface"]);

function isView(data: unknown): data is ArchitectureResponse {
	if (typeof data !== "object" || data === null) return false;
	const body = data as Record<string, unknown>;
	return Array.isArray(body.areas) && Array.isArray(body.interfaces);
}

export function architecturePath(
	scope: { kind: string; name: string } | null,
): string {
	if (!scope || !SCOPES.has(scope.kind)) return "architecture";
	return `architecture?${scope.kind}=${encodeURIComponent(scope.name)}`;
}

export function bindArchitecture(): void {
	architecture.reset();
	const active = $derived(navigation.route.name === "architecture");
	const path = $derived(architecturePath(architectureScope(navigation.route)));
	let previousPath = "";

	$effect(() => {
		polling.generation;
		if (!active) return;
		const requestPath = path;
		if (requestPath !== previousPath) architecture.reset();
		previousPath = requestPath;
		const controller = new AbortController();
		void getJson<ArchitectureResponse>(requestPath, {
			signal: controller.signal,
		})
			.then((data) => {
				if (controller.signal.aborted) return;
				if (isView(data)) {
					architecture.view = data;
					architecture.error = "";
				} else {
					architecture.view = null;
					architecture.error = "Architecture response is malformed";
				}
			})
			.catch((err: unknown) => {
				if (controller.signal.aborted) return;
				architecture.view = null;
				architecture.error = err instanceof Error ? err.message : String(err);
			});
		return () => controller.abort();
	});
}

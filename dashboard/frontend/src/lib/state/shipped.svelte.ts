import { getJson } from "../../api";
import type { ShippedResponse } from "../../api-types";
import { polling } from "./polling.svelte";
import { navigation } from "./route.svelte";

const RETRY_MS = 2_000;

class ShippedState {
	data = $state.raw<ShippedResponse | null>(null);
	error = $state("");
	retries = $state(0);

	reset(): void {
		this.data = null;
		this.error = "";
		this.retries = 0;
	}
}

export const shipped = new ShippedState();

function isShipped(data: unknown): data is ShippedResponse {
	return (
		typeof data === "object" &&
		data !== null &&
		"state" in data &&
		"changes" in data &&
		Array.isArray(data.changes)
	);
}

export function bindShipped(): void {
	shipped.reset();
	const active = $derived(navigation.route.name === "shipped");

	$effect(() => {
		if (!active) return;
		polling.generation;
		shipped.retries;
		let cancelled = false;
		let timer: ReturnType<typeof setTimeout> | undefined;
		void getJson<ShippedResponse>("shipped")
			.then((data) => {
				if (cancelled) return;
				shipped.data = isShipped(data) ? data : null;
				shipped.error = shipped.data ? "" : "Unexpected Shipped response.";
				if (shipped.data?.state === "loading")
					timer = setTimeout(() => {
						shipped.retries += 1;
					}, RETRY_MS);
			})
			.catch((error: unknown) => {
				if (cancelled) return;
				shipped.data = null;
				shipped.error = error instanceof Error ? error.message : String(error);
			});
		return () => {
			cancelled = true;
			clearTimeout(timer);
		};
	});
}

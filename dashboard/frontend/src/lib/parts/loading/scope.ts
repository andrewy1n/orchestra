import { getContext, setContext } from "svelte";

const KEY = Symbol("loading-sample");

export function markSample(): void {
	setContext(KEY, true);
}

export function inSample(): boolean {
	return getContext<boolean | undefined>(KEY) === true;
}

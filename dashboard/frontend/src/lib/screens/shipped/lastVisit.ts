import { projectPrefix } from "../../../api";

const KEY = "shipped-last-visit";

/** Return the time of the visit before this one, and record this visit. */
export function recordVisit(now = Date.now()): number | null {
	const key = `${KEY}${projectPrefix()}`;
	try {
		const stored = Number(localStorage.getItem(key));
		localStorage.setItem(key, String(now));
		return stored > 0 ? stored : null;
		// biome-ignore lint/plugin: blocked storage means no recorded visit
	} catch {
		return null;
	}
}

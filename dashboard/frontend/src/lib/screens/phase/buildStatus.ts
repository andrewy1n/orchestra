import type { DeliverResponse } from "../../../api-types";

export type StatusTone = "run" | "warn" | "bad" | "ok" | "dim";

export const LIVE_STATUSES = ["running", "waiting"];

export function isLive(data: DeliverResponse | null): boolean {
	return !!data?.run && LIVE_STATUSES.includes(data.run.status);
}

export function formatDuration(seconds: number): string {
	const whole = Math.max(0, Math.floor(seconds));
	const h = Math.floor(whole / 3600);
	const m = Math.floor((whole % 3600) / 60);
	const s = whole % 60;
	if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m`;
	if (m > 0) return `${m}m ${String(s).padStart(2, "0")}s`;
	return `${s}s`;
}

export function formatTokens(count: number): string {
	if (count >= 1_000_000) return `${(count / 1_000_000).toFixed(1)}M`;
	if (count >= 1_000) return `${Math.round(count / 1_000)}k`;
	return String(count);
}

export function nodeTone(status: string): StatusTone {
	if (["running", "in_progress", "repairing"].includes(status)) return "run";
	if (
		["done", "repaired", "resolved", "pass", "fixed", "passing"].includes(
			status,
		)
	)
		return "ok";
	if (
		[
			"failed",
			"failing",
			"broke",
			"blocked",
			"stalled",
			"contract-contradiction",
			"interrupted",
			"error",
		].includes(status)
	)
		return "bad";
	if (["partial", "fixing", "needs-work", "insufficient"].includes(status))
		return "warn";
	return "dim";
}

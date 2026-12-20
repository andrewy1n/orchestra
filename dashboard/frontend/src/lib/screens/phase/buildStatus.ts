import type { DeliverResponse } from "../../../api-types";

export type StatusTone = "run" | "warn" | "bad" | "ok" | "dim";

export interface BuildStatus {
	state: string;
	tone: StatusTone;
	meta: string[];
	notes: string[];
	metrics: { label: string; value: string }[];
}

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

function tone(status: string): StatusTone {
	if (status === "running") return "run";
	if (status === "waiting") return "warn";
	if (status === "stopped" || status === "failed" || status === "blocked")
		return "bad";
	if (status === "done" || status === "complete") return "ok";
	return "dim";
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

export function buildStatus(
	data: DeliverResponse,
	elapsedExtraS: number,
): BuildStatus {
	const run = data.run;
	const totals = data.totals;
	const elapsed = totals.elapsed_s + (isLive(data) ? elapsedExtraS : 0);
	const metrics = [
		{ label: "elapsed", value: formatDuration(elapsed) },
		{ label: "cost", value: `$${totals.cost_usd.toFixed(2)}` },
		{ label: "tokens", value: formatTokens(totals.tokens_total) },
		{ label: "verify rds", value: String(totals.verify_rounds) },
	];
	if (!run) {
		return {
			state: "no run",
			tone: "dim",
			meta: ["No deliver run recorded"],
			notes: [],
			metrics,
		};
	}
	const meta = [`PID ${run.pid}`, run.stage];
	const flags = run.flags;
	if (flags.runner) meta.push(`--runner ${flags.runner}`);
	if (flags.prefer.length) meta.push(`--prefer ${flags.prefer.join(",")}`);
	if (flags.exclude.length) meta.push(`--exclude ${flags.exclude.join(",")}`);
	const notes: string[] = [];
	if (run.status === "waiting") {
		const reason = run.waiting_reason || "waiting";
		notes.push(
			run.waiting_until ? `${reason} until ${run.waiting_until}` : reason,
		);
		if (totals.wait_s > 0)
			notes.push(`waited ${formatDuration(totals.wait_s)}`);
	}
	if (run.blocker) notes.push(`blocked: ${run.blocker}`);
	if (run.status === "stopped")
		notes.push("The driver process is gone. The run stopped.");
	return {
		state: run.status,
		tone: tone(run.status),
		meta,
		notes,
		metrics,
	};
}

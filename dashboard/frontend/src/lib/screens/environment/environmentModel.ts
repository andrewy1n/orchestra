import type {
	EnvironmentHost,
	EnvironmentRow,
	EnvironmentsResponse,
} from "../../../api-types";

export const EMPTY_ENVIRONMENTS: EnvironmentsResponse = {
	environments: [],
	host: { ownership: false, reason: "", sandbox: false },
	policy: "missing",
	policy_revision: "",
	reason: "",
};

export function isEnvironmentsResponse(
	value: unknown,
): value is EnvironmentsResponse {
	if (typeof value !== "object" || value === null) return false;
	const body = value as Record<string, unknown>;
	return (
		Array.isArray(body.environments) &&
		typeof body.policy === "string" &&
		typeof body.policy_revision === "string" &&
		typeof body.host === "object" &&
		body.host !== null
	);
}

export function shortenBranch(branch: string): string {
	const trimmed = branch.trim();
	if (!trimmed) return "";
	const parts = trimmed.split("/").filter(Boolean);
	const leaf = parts.at(-1) ?? trimmed;
	return leaf.length > 28 ? `${leaf.slice(0, 25)}…` : leaf;
}

export function phaseEnvironment(
	rows: EnvironmentRow[],
	effort: string,
	phase: string,
): EnvironmentRow | null {
	const matches = rows.filter(
		(row) =>
			row.kind === "phase" && row.effort === effort && row.phase === phase,
	);
	return matches.length === 1 ? (matches[0] ?? null) : null;
}

export function taskEnvironment(
	rows: EnvironmentRow[],
	effort: string,
	phase: string,
	task: string,
): EnvironmentRow | null {
	const matches = rows.filter(
		(row) =>
			row.kind === "task" &&
			row.effort === effort &&
			row.phase === phase &&
			row.task === task,
	);
	return matches.length === 1 ? (matches[0] ?? null) : null;
}

export function loopbackPreview(url: string | null | undefined): string {
	if (!url) return "";
	try {
		const parsed = new URL(url);
		if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "";
		if (
			parsed.hostname !== "localhost" &&
			parsed.hostname !== "127.0.0.1" &&
			parsed.hostname !== "[::1]" &&
			parsed.hostname !== "::1"
		) {
			return "";
		}
		return url;
	} catch {
		return "";
	}
}

export function healthSummary(row: EnvironmentRow | null): string {
	if (!row) return "Environment data is missing";
	if (row.availability === "removed") return "Worktree removed";
	if (row.availability === "replaced") return "Worktree replaced";
	if (row.availability === "unavailable" || row.availability === "unknown") {
		return row.reason || "Environment unavailable";
	}
	if (row.state === "starting") return "Starting…";
	if (row.state === "failed") return row.reason || "Setup failed";
	if (!row.services.length) {
		return row.state === "stopped" || row.state === "unknown"
			? "Services stopped"
			: "No services";
	}
	const healthy = row.services.filter(
		(service) => service.health === "healthy",
	);
	if (row.state === "healthy" && healthy.length === row.services.length) {
		return `${row.services.length} ${row.services.length === 1 ? "service" : "services"} healthy`;
	}
	if (row.services.some((service) => service.health === "failed")) {
		return "A service failed";
	}
	return row.health || row.state;
}

export function sandboxLabel(row: EnvironmentRow | null): string {
	if (!row || row.sandbox === null || row.sandbox === undefined) return "";
	return row.sandbox ? "Sandbox running" : "Sandbox off";
}

export function isolationLabel(row: EnvironmentRow | null): string {
	if (
		!row ||
		row.database_isolated === null ||
		row.database_isolated === undefined
	) {
		return "";
	}
	if (!row.database_isolated) return "Shared data";
	return row.seed ? `Isolated with ${row.seed} data` : "Isolated data";
}

export function cleanupLabel(row: EnvironmentRow | null): string {
	if (!row) return "";
	if (row.availability === "removed") return "Worktree removed";
	if (!row.cleanup) return "";
	if (row.cleanup.length === 0) return "Cleanup verified";
	return `Cleanup pending: ${row.cleanup.join(", ")}`;
}

export function ownerLabel(row: EnvironmentRow | null): string {
	if (!row) return "";
	if (row.owner_class === "job") return "Owned by delivery";
	if (row.owner_class === "human") return "Owned by this dashboard";
	if (row.owner_class === "none") return "No running owner";
	return "";
}

export function setupFailure(row: EnvironmentRow | null): string {
	if (!row) return "";
	if (row.state === "failed") return row.reason || "Environment setup failed";
	if (
		row.availability === "unavailable" &&
		row.reason &&
		/setup|sandbox|policy|ownership/i.test(row.reason)
	) {
		return row.reason;
	}
	return "";
}

export function canControl(row: EnvironmentRow | null): boolean {
	return !!row && row.actions.length > 0 && row.owner_class !== "job";
}

export function hostNote(host: EnvironmentHost | null, reason: string): string {
	if (reason) return reason;
	if (host?.reason) return host.reason;
	return "";
}

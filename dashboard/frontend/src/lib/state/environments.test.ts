import { describe, expect, it } from "vitest";
import type { EnvironmentRow } from "../../api-types";
import {
	cleanupLabel,
	healthSummary,
	isEnvironmentsResponse,
	isolationLabel,
	loopbackPreview,
	phaseEnvironment,
	setupFailure,
	shortenBranch,
	taskEnvironment,
} from "../screens/environment/environmentModel";

function row(over: Partial<EnvironmentRow> = {}): EnvironmentRow {
	return {
		actions: [],
		availability: "available",
		branch: "phase/bp-build",
		current: true,
		effort: "e2e-bp",
		generation: "stopped:1:2",
		health: "stopped",
		id: "env-1",
		identity: { device: 1, inode: 2 },
		kind: "phase",
		owner_class: "none",
		phase: "bp-build",
		reason: "",
		seed: "demo",
		services: [],
		state: "stopped",
		task: "",
		worktree: "/tmp/worktrees/bp-build",
		...over,
	};
}

describe("environment model", () => {
	it("shortens a branch to its last segment", () => {
		expect(shortenBranch("phase/bp-build")).toBe("bp-build");
		expect(shortenBranch("phase/a-very-long-worktree-environment-name")).toBe(
			"a-very-long-worktree-environment-name",
		);
	});

	it("keeps the seed out of the database label", () => {
		expect(isolationLabel(row({ database_isolated: true, seed: "demo" }))).toBe(
			"Isolated data",
		);
		expect(isolationLabel(row({ database_isolated: false }))).toBe(
			"Shared data",
		);
	});

	it("matches one phase or task and rejects ambiguous rows", () => {
		const rows = [
			row(),
			row({
				id: "task-1",
				kind: "task",
				task: "bp-build-1",
				branch: "task/bp-build/bp-build-1",
			}),
		];
		expect(phaseEnvironment(rows, "e2e-bp", "bp-build")?.id).toBe("env-1");
		expect(taskEnvironment(rows, "e2e-bp", "bp-build", "bp-build-1")?.id).toBe(
			"task-1",
		);
		expect(
			phaseEnvironment([row(), row({ id: "env-2" })], "e2e-bp", "bp-build"),
		).toBeNull();
	});

	it("keeps only loopback preview URLs", () => {
		expect(loopbackPreview("http://127.0.0.1:5214/")).toBe(
			"http://127.0.0.1:5214/",
		);
		expect(loopbackPreview("https://example.com")).toBe("");
	});

	it("does not infer cleanup from a completed task", () => {
		expect(cleanupLabel(row({ cleanup: undefined }))).toBe("");
		expect(cleanupLabel(row({ cleanup: [] }))).toBe("Cleanup verified");
		expect(cleanupLabel(row({ availability: "removed" }))).toBe(
			"Worktree removed",
		);
	});

	it("reports setup failure without treating missing data as healthy", () => {
		expect(healthSummary(null)).toBe("Environment data is missing");
		expect(healthSummary(row({ availability: "removed" }))).toBe(
			"Worktree removed",
		);
		expect(
			healthSummary(row({ state: "failed", reason: "API setup failed" })),
		).toBe("API setup failed");
		expect(
			setupFailure(row({ state: "failed", reason: "API setup failed" })),
		).toBe("API setup failed");
		expect(
			isEnvironmentsResponse({
				environments: [],
				host: { ownership: true, reason: "", sandbox: true },
				policy: "trusted",
				policy_revision: "abc",
				reason: "",
			}),
		).toBe(true);
	});
});

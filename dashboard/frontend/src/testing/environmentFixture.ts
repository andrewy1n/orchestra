import type { EnvironmentRow } from "../api-types";

export function environmentRow(
	over: Partial<EnvironmentRow> = {},
): EnvironmentRow {
	return {
		actions: ["stop", "restart"],
		availability: "available",
		branch: "phase/bp-build",
		current: true,
		database_isolated: true,
		effort: "e2e-bp",
		generation: "healthy:1:2",
		health: "healthy",
		id: "env-1",
		identity: { device: 1, inode: 2 },
		kind: "phase",
		owner_class: "human",
		phase: "bp-build",
		preview_url: "http://127.0.0.1:5214/",
		reason: "",
		sandbox: true,
		seed: "demo",
		services: [
			{
				health: "healthy",
				name: "web",
				url: "http://127.0.0.1:5214/",
			},
		],
		state: "healthy",
		task: "",
		worktree: "/tmp/worktrees/bp-build",
		cleanup: [],
		...over,
	};
}

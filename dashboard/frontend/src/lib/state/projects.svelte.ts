import { getSharedJson, projectPrefix } from "../../api";
import type { ProjectRow } from "../../api-types";

class ProjectsState {
	rows = $state<ProjectRow[]>([]);
	error = $state("");

	current = $derived(
		this.rows.find((row) =>
			projectPrefix() ? projectHref(row) === `${projectPrefix()}/` : row.launch,
		) ?? null,
	);

	async load(): Promise<void> {
		try {
			const data: unknown = await getSharedJson("projects");
			if (!isProjects(data)) throw new Error("Unexpected projects response.");
			this.rows = data;
			this.error = "";
		} catch (error: unknown) {
			this.error = error instanceof Error ? error.message : String(error);
		}
	}
}

export const projects = new ProjectsState();

export function projectHref(row: ProjectRow): string {
	return row.id === null ? "/" : `/p/${row.id}/`;
}

function isProjects(data: unknown): data is ProjectRow[] {
	return (
		Array.isArray(data) &&
		data.every(
			(row: unknown) =>
				typeof row === "object" &&
				row !== null &&
				"id" in row &&
				(row.id === null || typeof row.id === "string") &&
				"name" in row &&
				typeof row.name === "string" &&
				"root" in row &&
				typeof row.root === "string" &&
				"launch" in row &&
				typeof row.launch === "boolean" &&
				"error" in row &&
				typeof row.error === "string",
		)
	);
}

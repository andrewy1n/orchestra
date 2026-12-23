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
			this.rows = isProjects(data) ? data : [];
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
				"name" in row &&
				"launch" in row,
		)
	);
}

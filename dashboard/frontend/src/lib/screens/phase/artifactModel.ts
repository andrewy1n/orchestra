import { apiUrl } from "../../../api";

export type ArtifactKind = "html" | "markdown" | "diagram" | "text";

export interface ArtifactView {
	path: string;
	name: string;
	kind: ArtifactKind;
	url: string;
}

export function artifactKind(path: string): ArtifactKind {
	const lower = path.toLowerCase();
	if (lower.endsWith(".html") || lower.endsWith(".htm")) return "html";
	if (lower.endsWith(".md")) return "markdown";
	if (lower.endsWith(".mmd")) return "diagram";
	return "text";
}

export function artifactView(
	effort: string,
	phase: string,
	path: string,
): ArtifactView {
	const query = [
		`effort=${encodeURIComponent(effort)}`,
		`phase=${encodeURIComponent(phase)}`,
		`path=${encodeURIComponent(path)}`,
	].join("&");
	return {
		path,
		name: path.split("/").pop() || path,
		kind: artifactKind(path),
		url: apiUrl(`artifact?${query}`),
	};
}

export function diagramFence(source: string): string {
	return `\`\`\`mermaid\n${source.replace(/\n+$/, "")}\n\`\`\``;
}

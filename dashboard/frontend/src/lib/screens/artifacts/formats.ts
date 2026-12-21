import type { ArtifactRevisionSummary } from "../../../api-types";

export type ArtifactFormat = ArtifactRevisionSummary["format"];

const formats = {
	markdown: { source: true, zoom: false },
	html: { source: true, zoom: true },
	mermaid: { source: true, zoom: true },
	json: { source: true, zoom: false },
	text: { source: false, zoom: false },
	svg: { source: true, zoom: true },
	png: { source: false, zoom: true },
	jpeg: { source: false, zoom: true },
	webp: { source: false, zoom: true },
} satisfies Record<ArtifactFormat, { source: boolean; zoom: boolean }>;

export function artifactFormat(value: string): ArtifactFormat | null {
	return Object.hasOwn(formats, value) ? (value as ArtifactFormat) : null;
}

export function previewOptions(format: ArtifactFormat) {
	return formats[format];
}

export interface PreviewArtifact {
	id: string;
	format: string;
	url: string;
	title?: string;
}

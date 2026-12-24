import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(
	path.dirname(fileURLToPath(import.meta.url)),
	"../..",
);

export interface UiSource {
	file: string;
	text: string;
}

export function uiSources(): UiSource[] {
	const files = readdirSync(path.join(root, "src"), {
		recursive: true,
		encoding: "utf8",
	})
		.filter((file) => /\.(svelte|ts|css)$/.test(file))
		.filter((file) => !file.endsWith(".test.ts"))
		.filter((file) => !file.split(path.sep).includes("testing"))
		.map((file) => path.join("src", file));
	return [...files, "index.html"].sort().map((file) => ({
		file,
		text: readFileSync(path.join(root, file), "utf8"),
	}));
}

export function findLines(matches: (line: string) => boolean): string[] {
	return uiSources().flatMap(({ file, text }) =>
		text
			.split("\n")
			.flatMap((line, index) =>
				matches(line) ? [`${file}:${index + 1} ${line.trim()}`] : [],
			),
	);
}

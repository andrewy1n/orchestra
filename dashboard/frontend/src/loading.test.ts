import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const src = path.dirname(fileURLToPath(import.meta.url));
const OWNER = path.join("lib", "parts", "loading");
const LOADING_MARKUP = [
	/>\s*Loading\b/,
	/["'`]Loading [^"'`]*…/,
	/animate-pulse/,
	/skeleton/i,
];

function svelteFiles(): string[] {
	return readdirSync(src, { recursive: true, encoding: "utf8" }).filter(
		(file) => file.endsWith(".svelte") && !file.startsWith(OWNER),
	);
}

describe("loading states", () => {
	it("come only from the loading parts", () => {
		const files = svelteFiles();
		expect(files.length).toBeGreaterThan(50);
		expect(
			files.filter((file) => {
				const source = readFileSync(path.join(src, file), "utf8");
				return LOADING_MARKUP.some((pattern) => pattern.test(source));
			}),
		).toEqual([]);
	});
});

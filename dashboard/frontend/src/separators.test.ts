// @vitest-environment node
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const srcDir = path.dirname(fileURLToPath(import.meta.url));
const root = path.dirname(srcDir);

const ALLOWED: { file: string; reason: string }[] = [];

const BANNED =
	/[\u00b7\u2022]|&(middot|bull|centerdot);|&#(183|8226);|&#x0*(b7|2022);|\\u\{?0*(b7|2022)(?![0-9a-f])|\\xb7|\\0{0,4}(b7|2022)(?![0-9a-f])/i;

function uiSources(): string[] {
	const sources = readdirSync(srcDir, { recursive: true, encoding: "utf8" })
		.filter((file) => /\.(svelte|ts|css)$/.test(file))
		.filter((file) => !file.endsWith(".test.ts"))
		.filter((file) => !file.split(path.sep).includes("testing"))
		.map((file) => path.join("src", file));
	return [...sources, "index.html"].sort();
}

describe("separator characters", () => {
	it.each([
		"a \u00b7 b",
		"a \u2022 b",
		"&middot;",
		"&#8226;",
		'"\\u00B7"',
		'content: "\\00b7";',
	])("detects %s", (text) => {
		expect(BANNED.test(text)).toBe(true);
	});

	it.each(["a. b", "v1.2", "\\b7f", "\\u00b7a is not one", "1 * 2"])(
		"ignores %s",
		(text) => {
			expect(BANNED.test(text)).toBe(false);
		},
	);

	it("keeps middle dots and bullets out of the UI source", () => {
		const allowed = new Set(ALLOWED.map((entry) => entry.file));
		const hits = uiSources()
			.filter((file) => !allowed.has(file))
			.flatMap((file) =>
				readFileSync(path.join(root, file), "utf8")
					.split("\n")
					.flatMap((line, index) =>
						BANNED.test(line) ? [`${file}:${index + 1} ${line.trim()}`] : [],
					),
			);
		expect(hits).toEqual([]);
	});
});

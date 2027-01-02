// @vitest-environment node
import { execFileSync } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

const BIOME = resolve("node_modules/.bin/biome");

const guarded = (body: string): string =>
	`export function probe() {\n\ttry {\n\t\trun();\n${body}\n\t}\n}\n`;

const REJECTED = {
	emptyCatch: guarded("\t} catch {"),
	commentOnlyCatch: guarded("\t} catch {\n\t\t// ignore"),
	returnNull: guarded("\t} catch (error) {\n\t\treturn null;"),
	returnEmptyList: guarded("\t} catch {\n\t\treturn [];"),
	returnDefaultName: guarded("\t} catch {\n\t\treturn DEFAULT_THEME;"),
	promiseNull: "export const value = load().catch(() => null);\n",
	promiseNoop: "export const value = load().catch(() => {});\n",
	reasonlessIgnore: guarded("\t\t// biome-ignore lint/plugin\n\t} catch {"),
};

const ACCEPTED = {
	rethrow: guarded("\t} catch (error) {\n\t\tthrow error;"),
	recorded: guarded(
		"\t} catch (error) {\n\t\treport(error);\n\t\treturn null;",
	),
	handledPromise:
		"export const value = load().catch((error) => report(error));\n",
	reasonedIgnore: guarded(
		"\t\t// biome-ignore lint/plugin: blocked storage is supported\n\t} catch {",
	),
	reasonedPromise:
		"// biome-ignore lint/plugin: the caller reports the status\nexport const value = load().catch(() => null);\n",
};

let root = "";

function passes(source: string): boolean {
	writeFileSync(join(root, "src/probe.ts"), source);
	try {
		execFileSync(BIOME, ["lint", "--error-on-warnings", "src/probe.ts"], {
			cwd: root,
			stdio: "pipe",
		});
		return true;
	} catch (error) {
		const { status } = error as { status?: number };
		if (status !== 1) throw error;
		return false;
	}
}

beforeAll(() => {
	root = mkdtempSync(join(tmpdir(), "fail-loud-lint-"));
	mkdirSync(join(root, "src"));
	cpSync("biome.json", join(root, "biome.json"));
	cpSync("lint", join(root, "lint"), { recursive: true });
});

afterAll(() => rmSync(root, { recursive: true, force: true }));

describe("fail-loud lint rule", () => {
	it.each(Object.entries(REJECTED))("rejects %s", (_name, source) => {
		expect(passes(source)).toBe(false);
	});

	it.each(Object.entries(ACCEPTED))("accepts %s", (_name, source) => {
		expect(passes(source)).toBe(true);
	});
});

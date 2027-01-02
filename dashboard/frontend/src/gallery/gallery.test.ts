import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, describe, expect, it } from "vitest";
import { type MountedApp, mountApp } from "../testing/mountApp";
import Gallery from "./Gallery.svelte";

const here = path.dirname(fileURLToPath(import.meta.url));
const read = (file: string) => readFileSync(path.join(here, file), "utf8");

let app: MountedApp | undefined;

afterEach(() => {
	app?.unmount();
	app = undefined;
});

function guideParts(): string[] {
	const section =
		/## Shared parts\n([\s\S]*?)\n## /.exec(read("../../DESIGN.md"))?.[1] ?? "";
	return section
		.split("\n")
		.filter((line) => line.startsWith("| ") && !line.startsWith("| ---"))
		.flatMap((line) =>
			[...(line.split("|")[2] ?? "").matchAll(/`([\w-]+)`/g)].flatMap(
				(match) => match[1] ?? [],
			),
		);
}

describe("part gallery", () => {
	it("shows every part that the design guide names", () => {
		const parts = guideParts();
		const markup = read("Gallery.svelte").split("</script>").at(-1) ?? "";
		expect(parts.length).toBeGreaterThan(8);
		expect(
			parts.filter(
				(part) =>
					!new RegExp(
						`<${part}[\\s./>]|class="[^"]*(?<![\\w-])${part}(?![\\w-])`,
					).test(markup),
			),
		).toEqual([]);
	});

	it("renders each phase state and need", async () => {
		app = await mountApp(Gallery);
		const cards = [...document.querySelectorAll("[data-phase-card]")];
		expect(
			cards.filter((card) => !card.closest("[data-loading]")),
		).toHaveLength(3);
		expect(document.querySelectorAll("[data-needs]")).toHaveLength(2);
		expect(document.querySelectorAll(".surface .surface")).toHaveLength(0);
	});

	it("stays out of the production build", () => {
		expect(read("../../vite.config.ts")).not.toContain("gallery");
	});
});

// @vitest-environment node
import { describe, expect, it } from "vitest";
import { type UiSource, uiSources } from "./testing/uiSources";

const COLOUR =
	/#(?:[0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{3,4})\b|(?<![\w-])(?:rgba?|hsla?|hwb|oklch|oklab|lch|lab)\(|(?<![\w-])(?:bg|text|border|ring|fill|stroke|outline|shadow|from|via|to)-(?:red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose|slate|gray|zinc|neutral|stone)-\d+/gi;
const CORNER = /(?<![\w-])border(?:-[a-z]+)*-radius:\s*([^;}]+)/g;
const CORNER_VALUE =
	/^(?:(?:0|50%|inherit|var\(--(?:corner-small|corner|radius|surface-radius|pill)\))(?:\s+|$))+$/;
const CORNER_CLASS = /\brounded(?:-[a-z]+)*-\[(?!var\(--)[^\]]*\]/g;
const STATUS_GLYPH =
	/[\u25cf\u25cb\u25c9\u25ce\u25e6\u26ab\u26aa\u2b24\u23fa\u{1f534}\u{1f535}\u{1f7e0}-\u{1f7e4}]/gu;
const CHECK_ICON =
	/@lucide\/svelte\/icons\/(?:[a-z-]+-)?check(?:-[a-z]+)*["']/g;
const DOT_LIMIT = 12;

const CHECK_ICON_FILES = new Set([
	"src/lib/screens/MilestonePage.svelte",
	"src/lib/screens/ProjectSelector.svelte",
	"src/lib/screens/work/RequirementRing.svelte",
]);

function withoutTokens(text: string): string {
	return text.replace(/^(?::root|html\.dark)[^{]*\{[^}]*\}/gm, (block) =>
		block.replace(/[^\n]/g, " "),
	);
}

function matches(text: string, pattern: RegExp): string[] {
	return [...text.matchAll(pattern)].map((match) => match[0].trim());
}

function rawColours(text: string): string[] {
	return matches(withoutTokens(text), COLOUR);
}

function rawCorners(text: string): string[] {
	const values = [...text.matchAll(CORNER)]
		.map((match) => match[1]?.trim() ?? "")
		.filter((value) => !CORNER_VALUE.test(value));
	return [...values, ...matches(text, CORNER_CLASS)];
}

function pixels(block: string, property: string): number | null {
	const value = new RegExp(
		`(?<![\\w-])${property}:\\s*([\\d.]+)(px|rem);`,
	).exec(block);
	if (!value) return null;
	return Number(value[1]) * (value[2] === "rem" ? 16 : 1);
}

function statusDots(text: string): string[] {
	const rules = [...text.matchAll(/([^{}]+)\{([^{}]*)\}/g)].flatMap((match) => {
		const block = match[2] ?? "";
		const width = pixels(block, "width");
		const round = /border-radius:\s*(?:50%|var\(--pill\))/.test(block);
		return round &&
			width !== null &&
			width <= DOT_LIMIT &&
			width === pixels(block, "height")
			? [match[1]?.trim() ?? ""]
			: [];
	});
	const classes = matches(text, /(["'`])(?:(?!\1)[^\n])*\1/g).filter(
		(value) =>
			/\brounded-full\b/.test(value) &&
			(/\bsize-(?:[123]|[12]\.5)(?![\w.])/.test(value) ||
				/\bw-(?:[123]|[12]\.5)(?![\w.])/.test(value)),
	);
	return [...rules, ...classes, ...matches(text, STATUS_GLYPH)];
}

function report(
	find: (text: string) => string[],
	accepts: (source: UiSource) => boolean = () => true,
): string[] {
	return uiSources()
		.filter(accepts)
		.flatMap(({ file, text }) => find(text).map((hit) => `${file} ${hit}`));
}

const isOwnMarkup = ({ file }: UiSource) =>
	!file.startsWith("src/lib/components/ui/");

describe("design rules", () => {
	it.each([
		".a { color: #fff; }",
		".a { box-shadow: 0 1px 2px rgb(0 0 0 / 0.2); }",
		'<p class="bg-red-500">',
	])("detects the raw colour in %s", (text) => {
		expect(rawColours(text)).toHaveLength(1);
	});

	it.each([
		":root {\n\t--fail: #903b36;\n}",
		".a { color: color-mix(in oklab, var(--fail) 8%, var(--card)); }",
		'<a href="#/areas">',
	])("accepts the colour in %s", (text) => {
		expect(rawColours(text)).toEqual([]);
	});

	it.each([
		".a { border-radius: 6px; }",
		".a { border-top-left-radius: 1rem; }",
		'<p class="rounded-[10px]">',
	])("detects the raw corner in %s", (text) => {
		expect(rawCorners(text)).toHaveLength(1);
	});

	it.each([
		".a { border-radius: var(--surface-radius) var(--surface-radius) 0 0; }",
		'<p class="rounded-lg rounded-[var(--corner)]">',
	])("accepts the corner in %s", (text) => {
		expect(rawCorners(text)).toEqual([]);
	});

	it.each([
		".a {\n\twidth: 8px;\n\theight: 8px;\n\tborder-radius: 50%;\n}",
		'<span class="size-2 rounded-full"></span>',
		"\u25cf Active",
	])("detects the status dot in %s", (text) => {
		expect(statusDots(text)).toHaveLength(1);
	});

	it.each([
		".a {\n\twidth: 22px;\n\theight: 22px;\n\tborder-radius: 50%;\n}",
		'<span class="rounded-full px-2 py-0.5">3</span>',
	])("accepts the round shape in %s", (text) => {
		expect(statusDots(text)).toEqual([]);
	});

	it("keeps raw colours inside the theme tokens", () => {
		expect(report(rawColours)).toEqual([]);
	});

	it("takes every corner from a token", () => {
		expect(report(rawCorners, isOwnMarkup)).toEqual([]);
	});

	it("shows status without a dot", () => {
		expect(report(statusDots)).toEqual([]);
	});

	it("adds no check mark outside the reviewed places", () => {
		const files = uiSources()
			.filter(({ text }) => matches(text, CHECK_ICON).length > 0)
			.map(({ file }) => file);
		expect(files).toEqual([...CHECK_ICON_FILES].sort());
	});
});

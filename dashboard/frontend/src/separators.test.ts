// @vitest-environment node
import { describe, expect, it } from "vitest";
import { findLines } from "./testing/uiSources";

const BANNED =
	/[\u00b7\u2022\u2219\u22c5\u2027\u30fb]|&(middot|bull|centerdot);|&#(183|8226);|&#x0*(b7|2022);|\\u\{?0*(b7|2022)(?![0-9a-f])|\\xb7|\\0{0,4}(b7|2022)(?![0-9a-f])/i;

const SPACED_STOP = /[\w)}] \. [\w({]/;

describe("separator characters", () => {
	it.each([
		"a \u00b7 b",
		"a \u2022 b",
		"a \u2219 b",
		"a \u22c5 b",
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
		expect(findLines((line) => BANNED.test(line))).toEqual([]);
	});

	it("keeps a spaced full stop out of the markup", () => {
		expect(SPACED_STOP.test("3 tasks . 2 done")).toBe(true);
		expect(SPACED_STOP.test("{count} . {name}")).toBe(true);
		expect(SPACED_STOP.test("3 tasks. 2 done")).toBe(false);
		expect(findLines((line) => SPACED_STOP.test(line))).toEqual([]);
	});
});

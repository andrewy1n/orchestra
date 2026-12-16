import { describe, expect, it } from "vitest";
import { formatModelName, sentenceCase, warningLabel } from "./nodeLabels";

describe("formatModelName", () => {
	it("formats Claude ids", () => {
		expect(formatModelName("claude-sonnet-5-5")).toBe("Sonnet 5.5");
		expect(formatModelName("claude-haiku-5-5")).toBe("Haiku 5.5");
		expect(formatModelName("claude-fable-5-2")).toBe("Fable 5.2");
	});

	it("formats GPT ids", () => {
		expect(formatModelName("gpt-6.2-sol")).toBe("GPT-6.2 Sol");
		expect(formatModelName("gpt-5")).toBe("GPT-5");
	});

	it("formats Grok ids", () => {
		expect(formatModelName("grok-4.7-high")).toBe("Grok 4.7 High");
	});

	it("shows an unknown id as recorded", () => {
		expect(formatModelName("auto")).toBe("auto");
		expect(formatModelName("codex-mini")).toBe("codex-mini");
		expect(formatModelName("Claude Sonnet")).toBe("Claude Sonnet");
	});

	it("returns an empty string for a missing id", () => {
		expect(formatModelName(undefined)).toBe("");
	});
});

describe("warningLabel", () => {
	it("maps deviations to short text", () => {
		expect(warningLabel(undefined)).toBeUndefined();
		expect(warningLabel("Retried")).toBe("Retried");
		expect(warningLabel("light → heavy")).toBe("Tier up");
		expect(warningLabel("no runner available")).toBe("Blocked");
	});
});

describe("sentenceCase", () => {
	it("capitalizes the first letter and drops separators", () => {
		expect(sentenceCase("in_progress")).toBe("In progress");
		expect(sentenceCase("contract-contradiction")).toBe(
			"Contract contradiction",
		);
	});
});

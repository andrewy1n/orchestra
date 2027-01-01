import { describe, expect, it } from "vitest";
import {
	formatModelName,
	modelProvider,
	sentenceCase,
	warningLabel,
} from "./nodeLabels";

describe("formatModelName", () => {
	it("formats Claude ids", () => {
		expect(formatModelName("claude-sonnet-5-5")).toBe("Claude Sonnet 5.5");
		expect(formatModelName("claude-haiku-5-5")).toBe("Claude Haiku 5.5");
		expect(formatModelName("claude-fable-5-2")).toBe("Claude Fable 5.2");
	});

	it("formats GPT ids", () => {
		expect(formatModelName("gpt-6.2-sol")).toBe("GPT-6.2 Sol");
		expect(formatModelName("gpt-5")).toBe("GPT-5");
	});

	it("formats Grok ids", () => {
		expect(formatModelName("grok-4.7-high")).toBe("Grok 4.7 High");
	});

	it("formats Gemini ids", () => {
		expect(formatModelName("gemini-3.2-pro")).toBe("Gemini 3.2 Pro");
	});

	it("names the Cursor router", () => {
		expect(formatModelName("auto")).toBe("Cursor Auto");
	});

	it("shows an unknown id as recorded", () => {
		expect(formatModelName("codex-mini")).toBe("codex-mini");
		expect(formatModelName("Claude Sonnet")).toBe("Claude Sonnet");
	});

	it("returns an empty string for a missing id", () => {
		expect(formatModelName(undefined)).toBe("");
	});
});

describe("modelProvider", () => {
	it.each([
		["claude-opus-5-5", "claude"],
		["gpt-6.2-sol", "openai"],
		["codex-mini", "openai"],
		["grok-4.7-high", "grok"],
		["gemini-3.2-pro", "gemini"],
		["auto", "cursor"],
		["house-model", ""],
	])("knows who makes %s", (id, provider) => {
		expect(modelProvider(id)).toBe(provider);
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

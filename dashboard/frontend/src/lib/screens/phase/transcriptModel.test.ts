// @vitest-environment node
import { describe, expect, it } from "vitest";
import { parseTranscript } from "./transcriptModel";

describe("parseTranscript", () => {
	it("parses Codex NDJSON into prose blocks and grouped command/edit steps", () => {
		const raw = [
			'{"type":"thread.started","thread_id":"abc"}',
			'{"type":"turn.started"}',
			'{"type":"item.completed","item":{"id":"m1","type":"agent_message","text":"Checking tests first."}}',
			'{"type":"item.started","item":{"id":"c1","type":"command_execution","command":"/usr/bin/zsh -lc \\"uv run pytest\\""}}',
			'{"type":"item.completed","item":{"id":"c1","type":"command_execution","command":"/usr/bin/zsh -lc \\"uv run pytest\\"","aggregated_output":"FAILED test_a","exit_code":1}}',
			'{"type":"item.completed","item":{"id":"f1","type":"file_change","changes":[{"path":"orchestra/a.py"},{"path":"tests/test_a.py"}]}}',
			'{"type":"item.completed","item":{"id":"m2","type":"agent_message","text":"Fixed and verified."}}',
		].join("\n");

		const parsed = parseTranscript(raw);
		expect(parsed.structured).toBe(true);
		expect(parsed.messageCount).toBe(2);
		expect(parsed.stepCount).toBe(2);
		expect(parsed.failureCount).toBe(1);
		expect(parsed.blocks).toHaveLength(3);
		expect(parsed.blocks[0]).toMatchObject({
			kind: "message",
			text: "Checking tests first.",
		});
		expect(parsed.blocks[1]).toMatchObject({
			kind: "steps",
			items: [
				{
					kind: "command",
					command: "uv run pytest",
					output: "FAILED test_a",
					exitCode: 1,
					running: false,
				},
				{
					kind: "files",
					files: ["orchestra/a.py", "tests/test_a.py"],
				},
			],
		});
		expect(parsed.blocks[2]).toMatchObject({
			kind: "message",
			text: "Fixed and verified.",
		});
	});

	it("parses single-line Claude result JSON with duration", () => {
		const raw = JSON.stringify({
			type: "result",
			subtype: "success",
			is_error: false,
			duration_ms: 104302,
			result: "## Outcome\n\n- Shipped cleanly.",
		});

		const parsed = parseTranscript(raw);
		expect(parsed.structured).toBe(true);
		expect(parsed.blocks).toEqual([
			{
				kind: "result",
				key: "result:0",
				text: "## Outcome\n\n- Shipped cleanly.",
				isError: false,
				durationLabel: "1m 44s",
			},
		]);
	});

	it("skips a truncated leading partial JSON line and still parses valid lines", () => {
		const raw = [
			'ial_truncated_json"}',
			'{"type":"item.completed","item":{"id":"m1","type":"agent_message","text":"Recovered tail."}}',
			'{"type":"turn.failed","error":{"message":"Quota exceeded"}}',
		].join("\n");

		const parsed = parseTranscript(raw);
		expect(parsed.structured).toBe(true);
		expect(parsed.failureCount).toBe(1);
		expect(parsed.blocks).toMatchObject([
			{ kind: "message", text: "Recovered tail." },
			{ kind: "error", text: "Quota exceeded" },
		]);
	});

	it("leaves plain text transcripts unstructured", () => {
		const parsed = parseTranscript("line one\nline two");
		expect(parsed.structured).toBe(false);
		expect(parsed.blocks).toEqual([]);
	});
});

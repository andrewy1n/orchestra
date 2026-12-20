export interface TranscriptMessageEntry {
	kind: "message";
	key: string;
	text: string;
}

export interface TranscriptResultEntry {
	kind: "result";
	key: string;
	text: string;
	isError: boolean;
	durationLabel: string;
}

export interface TranscriptErrorEntry {
	kind: "error";
	key: string;
	text: string;
}

export interface TranscriptCommandEntry {
	kind: "command";
	key: string;
	command: string;
	output: string;
	exitCode: number | null;
	running: boolean;
}

export interface TranscriptFilesEntry {
	kind: "files";
	key: string;
	files: string[];
}

export interface TranscriptToolEntry {
	kind: "tool";
	key: string;
	title: string;
	detail: string;
	isError: boolean;
}

export interface TranscriptReasoningEntry {
	kind: "reasoning";
	key: string;
	text: string;
}

export type TranscriptStepEntry =
	| TranscriptCommandEntry
	| TranscriptFilesEntry
	| TranscriptToolEntry
	| TranscriptReasoningEntry;

export type TranscriptEntry =
	| TranscriptMessageEntry
	| TranscriptResultEntry
	| TranscriptErrorEntry
	| TranscriptStepEntry;

export type TranscriptBlock =
	| TranscriptMessageEntry
	| TranscriptResultEntry
	| TranscriptErrorEntry
	| { kind: "steps"; key: string; items: TranscriptStepEntry[] };

export interface ParsedTranscript {
	structured: boolean;
	entries: TranscriptEntry[];
	blocks: TranscriptBlock[];
	messageCount: number;
	stepCount: number;
	failureCount: number;
	raw: string;
}

type JsonObject = Record<string, unknown>;

function isObject(value: unknown): value is JsonObject {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asString(value: unknown): string {
	return typeof value === "string" ? value : "";
}

function asNumber(value: unknown): number | null {
	return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function formatMs(ms: number | null): string {
	if (ms === null || ms < 0) return "";
	const seconds = Math.round(ms / 1000);
	if (seconds < 60) return `${seconds}s`;
	const minutes = Math.floor(seconds / 60);
	const rem = seconds % 60;
	return rem ? `${minutes}m ${rem}s` : `${minutes}m`;
}

function cleanShellCommand(command: string): string {
	const trimmed = command.trim();
	const shellPrefix =
		/^\/(?:usr\/)?bin\/(?:zsh|bash|sh)\s+-l?c\s+([\s\S]+)$/.exec(trimmed);
	if (!shellPrefix) return trimmed;
	const inner = shellPrefix[1].trim();
	if (
		(inner.startsWith('"') && inner.endsWith('"')) ||
		(inner.startsWith("'") && inner.endsWith("'"))
	) {
		return inner.slice(1, -1).replaceAll('\\"', '"');
	}
	return inner;
}

function summarizeInput(input: unknown): string {
	if (typeof input === "string") return input;
	if (!isObject(input)) return "";
	for (const key of ["command", "path", "file_path", "pattern", "query"]) {
		const value = asString(input[key]);
		if (value) return value;
	}
	const compact = JSON.stringify(input);
	return compact.length > 200 ? `${compact.slice(0, 197)}…` : compact;
}

function isStepEntry(entry: TranscriptEntry): entry is TranscriptStepEntry {
	return (
		entry.kind === "command" ||
		entry.kind === "files" ||
		entry.kind === "tool" ||
		entry.kind === "reasoning"
	);
}

function groupBlocks(entries: TranscriptEntry[]): TranscriptBlock[] {
	const blocks: TranscriptBlock[] = [];
	for (const entry of entries) {
		if (!isStepEntry(entry)) {
			blocks.push(entry);
			continue;
		}
		const prev = blocks.at(-1);
		if (prev && prev.kind === "steps") {
			prev.items.push(entry);
		} else {
			blocks.push({ kind: "steps", key: `steps:${entry.key}`, items: [entry] });
		}
	}
	return blocks;
}

function parseItemEvent(
	obj: JsonObject,
	index: number,
	entries: TranscriptEntry[],
	byItemId: Map<string, number>,
): boolean {
	const type = asString(obj.type);
	if (type !== "item.started" && type !== "item.completed") return false;
	const item = isObject(obj.item) ? obj.item : null;
	if (!item) return true;

	const itemId = asString(item.id);
	const itemType = asString(item.type);
	const running = type === "item.started";

	if (itemType === "agent_message") {
		const text = asString(item.text).trim();
		if (text) {
			entries.push({ kind: "message", key: `msg:${itemId || index}`, text });
		}
		return true;
	}

	if (itemType === "reasoning") {
		const text = asString(item.text).trim();
		if (text) {
			entries.push({
				kind: "reasoning",
				key: `reason:${itemId || index}`,
				text,
			});
		}
		return true;
	}

	if (itemType === "command_execution") {
		const entry: TranscriptCommandEntry = {
			kind: "command",
			key: `cmd:${itemId || index}`,
			command: cleanShellCommand(asString(item.command)),
			output: asString(item.aggregated_output ?? item.output).trim(),
			exitCode: asNumber(item.exit_code),
			running,
		};
		const existing = itemId ? byItemId.get(itemId) : undefined;
		if (existing !== undefined) {
			entries[existing] = entry;
		} else {
			if (itemId) byItemId.set(itemId, entries.length);
			entries.push(entry);
		}
		return true;
	}

	if (itemType === "file_change") {
		const changes = Array.isArray(item.changes) ? item.changes : [];
		const files = changes
			.map((change) => (isObject(change) ? asString(change.path) : ""))
			.filter(Boolean);
		if (files.length) {
			const entry: TranscriptFilesEntry = {
				kind: "files",
				key: `files:${itemId || index}`,
				files,
			};
			const existing = itemId ? byItemId.get(itemId) : undefined;
			if (existing !== undefined) {
				entries[existing] = entry;
			} else {
				if (itemId) byItemId.set(itemId, entries.length);
				entries.push(entry);
			}
		}
		return true;
	}

	if (
		itemType === "web_search" ||
		itemType === "collab_tool_call" ||
		itemType === "mcp_tool_call"
	) {
		const title =
			asString(item.tool) ||
			asString(item.name) ||
			itemType.replaceAll("_", " ");
		const detail =
			asString(item.query) ||
			summarizeInput(item.arguments ?? item.input) ||
			asString(item.output);
		const entry: TranscriptToolEntry = {
			kind: "tool",
			key: `tool:${itemId || index}`,
			title,
			detail,
			isError: asString(item.status) === "failed",
		};
		const existing = itemId ? byItemId.get(itemId) : undefined;
		if (existing !== undefined) {
			entries[existing] = entry;
		} else {
			if (itemId) byItemId.set(itemId, entries.length);
			entries.push(entry);
		}
		return true;
	}

	return true;
}

function parseErrorEvent(
	obj: JsonObject,
	index: number,
	entries: TranscriptEntry[],
): boolean {
	const type = asString(obj.type);
	if (type !== "error" && type !== "turn.failed") return false;
	const nested = isObject(obj.error) ? asString(obj.error.message) : "";
	const text = (asString(obj.message) || nested).trim();
	if (text) {
		entries.push({ kind: "error", key: `err:${index}`, text });
	}
	return true;
}

function parseClaudeEvent(
	obj: JsonObject,
	index: number,
	entries: TranscriptEntry[],
): boolean {
	const type = asString(obj.type);

	if (type === "result") {
		const text = asString(obj.result).trim();
		if (text) {
			entries.push({
				kind: "result",
				key: `result:${index}`,
				text,
				isError: Boolean(obj.is_error),
				durationLabel: formatMs(asNumber(obj.duration_ms)),
			});
		}
		return true;
	}

	if (type === "assistant") {
		const message = isObject(obj.message) ? obj.message : null;
		const content =
			message && Array.isArray(message.content) ? message.content : [];
		for (const [blockIndex, block] of content.entries()) {
			if (!isObject(block)) continue;
			const blockType = asString(block.type);
			if (blockType === "text") {
				const text = asString(block.text).trim();
				if (text) {
					entries.push({
						kind: "message",
						key: `assistant:${index}:${blockIndex}`,
						text,
					});
				}
			} else if (blockType === "tool_use") {
				const name = asString(block.name) || "tool";
				entries.push({
					kind: "tool",
					key: `tool:${index}:${blockIndex}`,
					title: name,
					detail: summarizeInput(block.input),
					isError: false,
				});
			} else if (blockType === "thinking") {
				const text = asString(block.thinking).trim();
				if (text) {
					entries.push({
						kind: "reasoning",
						key: `thinking:${index}:${blockIndex}`,
						text,
					});
				}
			}
		}
		return true;
	}

	if (type === "user") {
		const message = isObject(obj.message) ? obj.message : null;
		const content =
			message && Array.isArray(message.content) ? message.content : [];
		for (const [blockIndex, block] of content.entries()) {
			if (!isObject(block) || asString(block.type) !== "tool_result") continue;
			const rawContent = block.content;
			const detail =
				typeof rawContent === "string"
					? rawContent.trim()
					: Array.isArray(rawContent)
						? rawContent
								.map((part) => (isObject(part) ? asString(part.text) : ""))
								.filter(Boolean)
								.join("\n")
								.trim()
						: "";
			if (detail || block.is_error) {
				entries.push({
					kind: "tool",
					key: `tool-result:${index}:${blockIndex}`,
					title: block.is_error ? "Tool error" : "Tool output",
					detail: detail || "(empty output)",
					isError: Boolean(block.is_error),
				});
			}
		}
		return true;
	}

	return false;
}

const KNOWN_PROTOCOL_TYPES = new Set([
	"thread.started",
	"turn.started",
	"turn.completed",
	"system",
	"init",
	"ping",
	"rate_limit_event",
]);

export function parseTranscript(raw: string): ParsedTranscript {
	if (!raw.trim()) {
		return {
			structured: false,
			entries: [],
			blocks: [],
			messageCount: 0,
			stepCount: 0,
			failureCount: 0,
			raw,
		};
	}

	const lines = raw.split("\n").filter((line) => line.trim().length > 0);
	const entries: TranscriptEntry[] = [];
	const byItemId = new Map<string, number>();
	let recognizedObjects = 0;

	for (const [index, line] of lines.entries()) {
		const trimmed = line.trim();
		if (!trimmed.startsWith("{")) continue;
		let parsed: unknown;
		try {
			parsed = JSON.parse(trimmed);
		} catch {
			continue;
		}
		if (!isObject(parsed) || typeof parsed.type !== "string") continue;

		if (
			parseItemEvent(parsed, index, entries, byItemId) ||
			parseErrorEvent(parsed, index, entries) ||
			parseClaudeEvent(parsed, index, entries) ||
			KNOWN_PROTOCOL_TYPES.has(parsed.type)
		) {
			recognizedObjects++;
		}
	}

	if (recognizedObjects === 0) {
		return {
			structured: false,
			entries: [],
			blocks: [],
			messageCount: 0,
			stepCount: 0,
			failureCount: 0,
			raw,
		};
	}

	let messageCount = 0;
	let stepCount = 0;
	let failureCount = 0;
	for (const entry of entries) {
		if (entry.kind === "message" || entry.kind === "result") {
			messageCount++;
			if (entry.kind === "result" && entry.isError) failureCount++;
		} else if (entry.kind === "error") {
			failureCount++;
		} else {
			stepCount++;
			if (
				(entry.kind === "command" &&
					entry.exitCode !== null &&
					entry.exitCode !== 0) ||
				(entry.kind === "tool" && entry.isError)
			) {
				failureCount++;
			}
		}
	}

	return {
		structured: true,
		entries,
		blocks: groupBlocks(entries),
		messageCount,
		stepCount,
		failureCount,
		raw,
	};
}

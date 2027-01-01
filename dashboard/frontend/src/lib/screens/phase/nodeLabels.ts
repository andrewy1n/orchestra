const CLAUDE = /^claude-(opus|sonnet|haiku|fable)-(\d+(?:-\d+)*)$/;
const GPT = /^gpt-(\d+(?:\.\d+)*)((?:-[a-z][a-z0-9]*)*)$/;
const GEMINI = /^gemini-(\d+(?:\.\d+)*)((?:-[a-z][a-z0-9]*)*)$/;
const GROK = /^grok-(\d+(?:\.\d+)*)((?:-[a-z][a-z0-9]*)*)$/;

function words(suffix: string): string {
	return suffix
		.split("-")
		.filter(Boolean)
		.map((word) => word.charAt(0).toUpperCase() + word.slice(1))
		.join(" ");
}

export function modelProvider(id: string): string {
	if (id.startsWith("claude-")) return "claude";
	if (id.startsWith("gpt-") || id.startsWith("codex-")) return "openai";
	if (id.startsWith("grok-")) return "grok";
	if (id.startsWith("gemini-")) return "gemini";
	return id === "auto" ? "cursor" : "";
}

export function formatModelName(id: string | undefined): string {
	if (!id) return "";
	if (id === "auto") return "Cursor Auto";
	const claude = CLAUDE.exec(id);
	if (claude) {
		const family = claude[1] ?? "";
		return `Claude ${family.charAt(0).toUpperCase()}${family.slice(1)} ${(claude[2] ?? "").replaceAll("-", ".")}`;
	}
	const gpt = GPT.exec(id);
	if (gpt)
		return [`GPT-${gpt[1]}`, words(gpt[2] ?? "")].filter(Boolean).join(" ");
	const grok = GROK.exec(id);
	if (grok)
		return [`Grok ${grok[1]}`, words(grok[2] ?? "")].filter(Boolean).join(" ");
	const gemini = GEMINI.exec(id);
	if (gemini)
		return [`Gemini ${gemini[1]}`, words(gemini[2] ?? "")]
			.filter(Boolean)
			.join(" ");
	return id;
}

export function warningLabel(
	deviation: string | undefined,
): string | undefined {
	if (!deviation) return undefined;
	if (deviation === "Retried") return "Retried";
	if (/→|->|tier/i.test(deviation)) return "Tier up";
	return "Blocked";
}

export function sentenceCase(status: string): string {
	const text = status.replaceAll("_", " ").replaceAll("-", " ");
	return text.charAt(0).toUpperCase() + text.slice(1);
}

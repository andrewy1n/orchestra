export interface SplitText {
	head: string;
	rest: string;
}

const SENTENCE = /^([\s\S]+?[.!?])\s+(?=[A-Z`[*])/;

function balanced(text: string): boolean {
	return text.split("`").length % 2 === 1 && text.split("**").length % 2 === 1;
}

export function splitSentence(text: string): SplitText {
	const clean = text.trim();
	const head = SENTENCE.exec(clean)?.[1] ?? clean;
	if (!balanced(head)) return { head: clean, rest: "" };
	return { head, rest: clean.slice(head.length).trim() };
}

export function firstParagraph(text: string): string {
	return text.trim().split(/\n\s*\n|\n(?=\s*[-*] )/)[0] ?? "";
}

export function listItems(body: string): string[] {
	const parts = body
		.split(/^[-*] /m)
		.map((item) => item.trim())
		.filter(Boolean);
	return parts;
}

export function markdownSection(body: string, title: string): string {
	const lines = body.split("\n");
	const start = lines.findIndex((line) => line.trim() === `## ${title}`);
	if (start < 0) return "";
	const end = lines.findIndex(
		(line, index) => index > start && /^##? /.test(line),
	);
	return lines
		.slice(start + 1, end < 0 ? undefined : end)
		.join("\n")
		.trim();
}

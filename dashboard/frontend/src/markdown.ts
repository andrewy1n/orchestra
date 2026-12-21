/**
 * Small markdown renderer matching the dashboard spike:
 * headings (##), lists, fenced code, **bold**, `code`.
 * Optional deep-link context linkifies known reference tokens.
 */

import { linkifyText, type RefContext } from "./links";

function esc(value: string): string {
	return value
		.replace(/&/g, "&amp;")
		.replace(/</g, "&lt;")
		.replace(/>/g, "&gt;")
		.replace(/"/g, "&quot;");
}

function plain(text: string, ctx?: RefContext | null): string {
	if (ctx) return linkifyText(text, ctx, esc);
	return esc(text);
}

interface InlinePart {
	kind: "plain" | "bold" | "code";
	text: string;
}

export function inlineMarkdown(text: string): InlinePart[] {
	return text
		.split(/(\*\*[^*]+\*\*|`[^`]+`)/g)
		.flatMap<InlinePart>((part, index) => {
			if (!part) return [];
			if (index % 2 === 0) return [{ kind: "plain", text: part }];
			if (part.startsWith("**"))
				return [{ kind: "bold", text: part.slice(2, -2) }];
			return [{ kind: "code", text: part.slice(1, -1) }];
		});
}

function inline(text: string, ctx?: RefContext | null): string {
	return inlineMarkdown(text)
		.map((part) => {
			if (part.kind === "bold") return `<strong>${esc(part.text)}</strong>`;
			if (part.kind === "code") return `<code>${esc(part.text)}</code>`;
			return plain(part.text, ctx);
		})
		.join("");
}

/** Render inline markdown (**bold**, `code`) to safe HTML. */
export function renderInlineMarkdown(
	src: string,
	ctx?: RefContext | null,
): string {
	return inline(src || "", ctx);
}

type MarkdownBlock =
	| { kind: "ul" | "ol"; items: string[] }
	| { kind: "h3" | "h4" | "p"; text: string }
	| { kind: "pre"; text: string; mermaid: boolean };

export function markdownBlocks(src: string): MarkdownBlock[] {
	const lines = (src || "").split("\n");
	const parts: MarkdownBlock[] = [];
	let listTag: "ul" | "ol" | null = null;
	let item: string[] = [];
	let items: string[] = [];

	const closeItem = () => {
		if (!item.length) return;
		items.push(item.join(" "));
		item = [];
	};

	const closeList = () => {
		closeItem();
		if (listTag) {
			parts.push({ kind: listTag, items });
			items = [];
			listTag = null;
		}
	};

	const openList = (tag: "ul" | "ol") => {
		if (listTag && listTag !== tag) closeList();
		listTag = tag;
	};

	const paragraph: string[] = [];
	const flushParagraph = () => {
		if (!paragraph.length) return;
		parts.push({ kind: "p", text: paragraph.join(" ") });
		paragraph.length = 0;
	};

	for (let i = 0; i < lines.length; i++) {
		const line = lines[i] ?? "";
		const fence = /^\s*```\s*(\w*)/.exec(line);
		if (fence) {
			closeList();
			flushParagraph();
			const code: string[] = [];
			i += 1;
			while (i < lines.length && !/^\s*```/.test(lines[i] ?? "")) {
				code.push(lines[i] ?? "");
				i += 1;
			}
			parts.push({
				kind: "pre",
				text: code.join("\n"),
				mermaid: fence[1] === "mermaid",
			});
			continue;
		}
		const heading = /^(#{1,3})\s+(.+)$/.exec(line);
		if (heading) {
			closeList();
			flushParagraph();
			const tag = heading[1].length === 1 ? "h3" : "h4";
			parts.push({ kind: tag, text: heading[2] });
			continue;
		}
		if (/^R\d+:/.test(line)) {
			flushParagraph();
			openList("ul");
			closeItem();
			item.push(line.trim());
			continue;
		}
		const bullet = /^[-*]\s+(.+)$/.exec(line);
		if (bullet) {
			flushParagraph();
			openList("ul");
			closeItem();
			item.push(bullet[1] ?? "");
			continue;
		}
		const numbered = /^\d+[.)]\s+(.+)$/.exec(line);
		if (numbered) {
			flushParagraph();
			openList("ol");
			closeItem();
			item.push(numbered[1] ?? "");
			continue;
		}
		if (listTag && /^\s+\S/.test(line)) {
			item.push(line.trim());
			continue;
		}
		if (!line.trim()) {
			closeList();
			flushParagraph();
			continue;
		}
		closeList();
		paragraph.push(line.trim());
	}
	closeList();
	flushParagraph();
	return parts;
}

/** Render a markdown-ish body to escaped HTML for dashboard overlays. */
export function renderMarkdown(src: string, ctx?: RefContext | null): string {
	return markdownBlocks(src)
		.map((block) => {
			switch (block.kind) {
				case "ul":
				case "ol":
					return `<${block.kind}>${block.items.map((item) => `<li>${inline(item, ctx)}</li>`).join("")}</${block.kind}>`;
				case "pre":
					return `<pre${block.mermaid ? " data-mermaid" : ""}><code>${esc(block.text)}</code></pre>`;
				case "p":
					return `<p>${inline(block.text, ctx)}</p>`;
				default:
					return `<${block.kind}>${esc(block.text)}</${block.kind}>`;
			}
		})
		.join("");
}

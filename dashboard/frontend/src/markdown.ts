/**
 * Markdown rendering over the `marked` lexer. Raw HTML in the source is always
 * shown as text. Optional deep-link context linkifies known reference tokens.
 */

import { Lexer, type MarkedToken, type Token } from "marked";

import { linkifyText, type RefContext } from "./links";

function esc(value: string): string {
	return value
		.replace(/&/g, "&amp;")
		.replace(/</g, "&lt;")
		.replace(/>/g, "&gt;")
		.replace(/"/g, "&quot;");
}

/** The default lexer emits no extension tokens, so every token is a known kind. */
export function known(token: Token): MarkedToken {
	return token as MarkedToken;
}

function requirementItems(src: string): string {
	let fenced = false;
	return src
		.split("\n")
		.map((line) => {
			if (/^\s*(```|~~~)/.test(line)) fenced = !fenced;
			return !fenced && /^R\d+:/.test(line) ? `- ${line}` : line;
		})
		.join("\n");
}

export function markdownTokens(src: string): Token[] {
	return Lexer.lex(requirementItems((src || "").replace(/\r\n?/g, "\n")));
}

export function safeHref(href: string): string | null {
	return /^(https?:|mailto:|#\/)/i.test(href) ? href : null;
}

export function softText(text: string): string {
	return text.replace(/\n/g, " ");
}

function inline(tokens: Token[], ctx?: RefContext | null): string {
	return tokens
		.map((raw) => {
			const token = known(raw);
			switch (token.type) {
				case "strong":
					return `<strong>${inline(token.tokens, ctx)}</strong>`;
				case "em":
					return `<em>${inline(token.tokens, ctx)}</em>`;
				case "del":
					return `<del>${inline(token.tokens, ctx)}</del>`;
				case "codespan":
					return `<code>${esc(token.text)}</code>`;
				case "br":
					return "<br>";
				case "link":
				case "image": {
					const label =
						token.type === "link" ? inline(token.tokens) : esc(token.text);
					const href = safeHref(token.href);
					return href
						? `<a href="${esc(href)}" rel="noopener noreferrer">${label || esc(href)}</a>`
						: label;
				}
				case "text":
					if (token.tokens) return inline(token.tokens, ctx);
					return ctx
						? linkifyText(softText(token.text), ctx, esc)
						: esc(softText(token.text));
				case "escape":
					return esc(token.text);
				default:
					return esc(token.raw);
			}
		})
		.join("");
}

/** Render inline markdown to safe HTML. */
export function renderInlineMarkdown(
	src: string,
	ctx?: RefContext | null,
): string {
	return inline(Lexer.lexInline(src || ""), ctx);
}

function blocks(tokens: Token[], ctx?: RefContext | null): string {
	return tokens
		.map((raw) => {
			const token = known(raw);
			switch (token.type) {
				case "space":
				case "def":
					return "";
				case "heading": {
					const tag = token.depth === 1 ? "h3" : "h4";
					return `<${tag}>${inline(token.tokens)}</${tag}>`;
				}
				case "paragraph":
					return `<p>${inline(token.tokens, ctx)}</p>`;
				case "code":
					return `<pre${token.lang === "mermaid" ? " data-mermaid" : ""}><code>${esc(token.text)}</code></pre>`;
				case "blockquote":
					return `<blockquote>${blocks(token.tokens, ctx)}</blockquote>`;
				case "hr":
					return "<hr>";
				case "list": {
					const tag = token.ordered ? "ol" : "ul";
					const start =
						token.ordered && token.start !== 1 ? ` start="${token.start}"` : "";
					const items = token.items.map((item) => {
						const box = item.task
							? `<input type="checkbox" disabled${item.checked ? " checked" : ""}> `
							: "";
						return `<li>${box}${blocks(item.tokens, ctx)}</li>`;
					});
					return `<${tag}${start}>${items.join("")}</${tag}>`;
				}
				case "table": {
					const row = (cells: typeof token.header, tag: "th" | "td") =>
						`<tr>${cells
							.map((cell) => {
								const align = cell.align
									? ` style="text-align:${cell.align}"`
									: "";
								return `<${tag}${align}>${inline(cell.tokens, ctx)}</${tag}>`;
							})
							.join("")}</tr>`;
					return `<div class="md-table"><table><thead>${row(token.header, "th")}</thead><tbody>${token.rows.map((cells) => row(cells, "td")).join("")}</tbody></table></div>`;
				}
				case "html":
					return token.block ? `<p>${esc(token.text)}</p>` : esc(token.text);
				default:
					return inline([token], ctx);
			}
		})
		.join("");
}

/** Render a markdown body to escaped HTML for dashboard overlays. */
export function renderMarkdown(src: string, ctx?: RefContext | null): string {
	return blocks(markdownTokens(src), ctx);
}

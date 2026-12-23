// @vitest-environment node
import { describe, expect, it } from "vitest";

import { renderInlineMarkdown, renderMarkdown } from "./markdown";

describe("renderInlineMarkdown", () => {
	it("renders inline code and bold while escaping HTML", () => {
		const html = renderInlineMarkdown(
			"Include `trigger` for **deferred** <tag> ideas",
		);
		expect(html).toContain("<code>trigger</code>");
		expect(html).toContain("<strong>deferred</strong>");
		expect(html).toContain("&lt;tag&gt;");
	});
});

describe("renderMarkdown", () => {
	it("renders headings, paragraphs, bold, and code", () => {
		const html = renderMarkdown(
			"## Problem\n\nThe **store** is visible via `dashboard.model`.",
		);
		expect(html).toContain("<h4>Problem</h4>");
		expect(html).toContain("<strong>store</strong>");
		expect(html).toContain("<code>dashboard.model</code>");
		expect(html).toContain("<p>");
	});

	it("renders lists and fenced code", () => {
		const html = renderMarkdown("- one\n- two\n\n```\nconst x = 1\n```");
		expect(html).toContain("<ul>");
		expect(html).toContain("<li>one</li>");
		expect(html).toContain("<pre><code>const x = 1</code></pre>");
	});

	it("keeps wrapped lines on the same bullet and numbers ordered lists", () => {
		const bullets = renderMarkdown("- first line\n  continues here\n- second");
		expect(bullets).toContain("<li>first line continues here</li>");
		expect(bullets).toContain("<li>second</li>");
		const numbers = renderMarkdown("1. alpha\n   more\n2. beta");
		expect(numbers).toContain("<ol>");
		expect(numbers).toContain("<li>alpha more</li>");
		expect(numbers).toContain("<li>beta</li>");
	});

	it("escapes raw HTML", () => {
		const html = renderMarkdown("<script>alert(1)</script>");
		expect(html).not.toContain("<script>");
		expect(html).toContain("&lt;script&gt;");
	});
});

describe("mermaid fences", () => {
	it("marks a mermaid fence with data-mermaid", () => {
		const html = renderMarkdown("```mermaid\ngraph TD\n```");
		expect(html).toContain("<pre data-mermaid>");
	});

	it("does not mark other fences", () => {
		expect(renderMarkdown("```js\nx\n```")).toContain("<pre><code>");
	});
});

describe("GitHub markdown", () => {
	it("renders a pipe table with inline formatting in its cells", () => {
		const html = renderMarkdown(
			"| PR | Path |\n|---|---|\n| #181 | `a.py` |\n| #185 | **b** |",
		);
		expect(html).toContain('<div class="md-table"><table>');
		expect(html).toContain("<th>PR</th>");
		expect(html).toContain("<td><code>a.py</code></td>");
		expect(html).toContain("<td><strong>b</strong></td>");
	});

	it("renders links, emphasis, quotes and nested lists", () => {
		const html = renderMarkdown(
			"[docs](https://example.com) *soft*\n\n> quoted\n\n- a\n  - b",
		);
		expect(html).toContain('<a href="https://example.com"');
		expect(html).toContain("<em>soft</em>");
		expect(html).toContain("<blockquote><p>quoted</p></blockquote>");
		expect(html).toContain("<li>a<ul><li>b</li></ul></li>");
	});

	it.each([
		"[x](javascript:alert(1))",
		"[x](data:text/html,hi)",
		"![x](https&#58;//example.com/a.png)",
		"[x](relative/path)",
	])("does not link %s", (source) => {
		expect(renderMarkdown(source)).toBe("<p>x</p>");
	});
});

it("aligns table columns with a style that the stylesheet cannot override", () => {
	const html = renderMarkdown("| a |\n|--:|\n| 1 |");
	expect(html).toContain('<td style="text-align:right">1</td>');
});

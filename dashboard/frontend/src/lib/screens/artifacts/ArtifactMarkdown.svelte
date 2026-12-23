<script lang="ts">
  import type { Token, Tokens } from "marked";
  import { type RefContext, referenceParts } from "../../../links";
  import { known, markdownTokens, safeHref, softText } from "../../../markdown";

  let { source, linkCtx }: { source: string; linkCtx: RefContext | null } = $props();
  const tokens = $derived(markdownTokens(source));
</script>

{#snippet refs(text: string, ctx: RefContext | null)}
  {#each ctx ? referenceParts(text, ctx) : [text] as ref}
    {#if typeof ref === "string"}{ref}{:else}<a href={ref.href} data-ref={ref.kind} title={ref.token}>{ref.label}</a>{/if}
  {/each}
{/snippet}

{#snippet inline(list: Token[], ctx: RefContext | null)}
  {#each list as raw}
    {@const token = known(raw)}
    {#if token.type === "strong"}
      <strong>{@render inline(token.tokens, ctx)}</strong>
    {:else if token.type === "em"}
      <em>{@render inline(token.tokens, ctx)}</em>
    {:else if token.type === "del"}
      <del>{@render inline(token.tokens, ctx)}</del>
    {:else if token.type === "codespan"}
      <code>{token.text}</code>
    {:else if token.type === "br"}
      <br />
    {:else if token.type === "link"}
      {@const href = safeHref(token.href)}
      {#if href}
        <a {href} rel="noopener noreferrer">{#if token.tokens.length}{@render inline(token.tokens, null)}{:else}{href}{/if}</a>
      {:else}{@render inline(token.tokens, null)}{/if}
    {:else if token.type === "image"}
      {@const href = safeHref(token.href)}
      {#if href}
        <a {href} rel="noopener noreferrer">{token.text || href}</a>
      {:else}{token.text}{/if}
    {:else if token.type === "text"}
      {#if token.tokens}{@render inline(token.tokens, ctx)}{:else}{@render refs(softText(token.text), ctx)}{/if}
    {:else if token.type === "escape" || token.type === "html"}{token.text}{:else}{token.raw}{/if}
  {/each}
{/snippet}

{#snippet cells(row: Tokens.TableCell[], tag: "th" | "td")}
  <tr>
    {#each row as cell}
      <svelte:element this={tag} style:text-align={cell.align}>{@render inline(cell.tokens, linkCtx)}</svelte:element>
    {/each}
  </tr>
{/snippet}

{#snippet blocks(list: Token[])}
  {#each list as raw}
    {@const token = known(raw)}
    {#if token.type === "heading"}
      <svelte:element this={token.depth === 1 ? "h3" : "h4"}>{@render inline(token.tokens, null)}</svelte:element>
    {:else if token.type === "paragraph"}
      <p>{@render inline(token.tokens, linkCtx)}</p>
    {:else if token.type === "code"}
      <pre><code>{token.text}</code></pre>
    {:else if token.type === "blockquote"}
      <blockquote>{@render blocks(token.tokens)}</blockquote>
    {:else if token.type === "hr"}
      <hr />
    {:else if token.type === "list"}
      <svelte:element this={token.ordered ? "ol" : "ul"} start={token.ordered ? token.start || undefined : undefined}>
        {#each token.items as item}
          <li>{#if item.task}<input type="checkbox" disabled checked={item.checked} />{" "}{/if}{@render blocks(item.tokens)}</li>
        {/each}
      </svelte:element>
    {:else if token.type === "table"}
      <div class="md-table">
        <table>
          <thead>{@render cells(token.header, "th")}</thead>
          <tbody>
            {#each token.rows as row}{@render cells(row, "td")}{/each}
          </tbody>
        </table>
      </div>
    {:else if token.type === "html"}
      <p>{token.text}</p>
    {:else if token.type !== "space" && token.type !== "def"}
      {@render inline([token], linkCtx)}
    {/if}
  {/each}
{/snippet}

<div class="md p-4 text-sm">{@render blocks(tokens)}</div>

<style>
  .md :global(:is(h3, h4)) {
    margin: 1.25em 0 0.5em;
    color: var(--foreground);
    font-weight: 600;
    line-height: 1.25;
  }
  .md :global(:is(h3, h4):first-child) {
    margin-top: 0;
  }
  .md :global(h3) {
    font-size: var(--text-xl);
  }
  .md :global(h4) {
    font-size: var(--text-base);
  }
</style>

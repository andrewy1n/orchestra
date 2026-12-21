<script lang="ts">
  import { type RefContext, referenceParts } from "../../../links";
  import { inlineMarkdown, markdownBlocks } from "../../../markdown";

  let { source, linkCtx }: { source: string; linkCtx: RefContext | null } = $props();
  const blocks = $derived(markdownBlocks(source.replace(/\r\n?/g, "\n")));
</script>

{#snippet inline(text: string)}
  {#each inlineMarkdown(text) as part}
    {#if part.kind === "bold"}
      <strong>{part.text}</strong>
    {:else if part.kind === "code"}
      <code>{part.text}</code>
    {:else}
      {#each linkCtx ? referenceParts(part.text, linkCtx) : [part.text] as ref}
        {#if typeof ref === "string"}{ref}{:else}<a href={ref.href} data-ref={ref.kind} title={ref.token}>{ref.label}</a>{/if}
      {/each}
    {/if}
  {/each}
{/snippet}

<div class="md p-2 text-sm">
  {#each blocks as block}
    {#if block.kind === "ul" || block.kind === "ol"}
      <svelte:element this={block.kind}>
        {#each block.items as item}
          <li>{@render inline(item)}</li>
        {/each}
      </svelte:element>
    {:else if block.kind === "pre"}
      <pre><code>{block.text}</code></pre>
    {:else if block.kind === "p"}
      <p>{@render inline(block.text)}</p>
    {:else if "text" in block}
      <svelte:element this={block.kind}>{block.text}</svelte:element>
    {/if}
  {/each}
</div>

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

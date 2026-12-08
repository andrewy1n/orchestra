<script lang="ts">
  import { Button } from "$lib/components/ui/button/index.js";
  import type { NeedsYouItem } from "../../api-types";

  let { items, showEffort = false }: { items: NeedsYouItem[]; showEffort?: boolean } = $props();
  let copy = $state<{ key: string; ok: boolean } | null>(null);

  function keyOf(item: NeedsYouItem): string {
    return `${item.effort}/${item.id}`;
  }

  async function copyPrompt(item: NeedsYouItem) {
    try {
      await navigator.clipboard.writeText(item.prompt);
      copy = { key: keyOf(item), ok: true };
    } catch {
      copy = { key: keyOf(item), ok: false };
    }
  }
</script>

{#each items as item (keyOf(item))}
  {@const result = copy?.key === keyOf(item) ? copy : null}
  <div class="lrow needs-row" data-needs={item.id}>
    <a class="needs-link" href={item.href}>
      <span class="needs-title">{item.title}</span>
      <span class="meta" title={item.text}>
        {#if showEffort && item.effort}<span data-need-effort>{item.effort}</span> ·{/if}
        {item.text}
      </span>
    </a>
    <Button
      type="button"
      variant="outline"
      size="xs"
      title={item.prompt}
      data-copy-prompt
      onclick={() => copyPrompt(item)}
    >
      {result ? (result.ok ? "Copied" : "Copy failed") : "Copy prompt"}
    </Button>
    {#if result && !result.ok}
      <code class="needs-prompt">{item.prompt}</code>
    {/if}
  </div>
{/each}

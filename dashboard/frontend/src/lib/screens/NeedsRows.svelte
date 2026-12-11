<script lang="ts">
  import { Button } from "$lib/components/ui/button/index.js";
  import type { NeedsYouItem } from "../../api-types";
  import { NEED_KIND_LABELS } from "../../needKinds";

  let { items, showEffort = false }: { items: NeedsYouItem[]; showEffort?: boolean } = $props();
  let copy = $state<{ key: string; ok: boolean } | null>(null);

  function keyOf(item: NeedsYouItem): string {
    return `${item.effort}/${item.id}`;
  }

  async function copyPrompt(item: NeedsYouItem): Promise<void> {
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
    <span class="needs-kind" data-need-kind={item.kind}>{NEED_KIND_LABELS[item.kind]}</span>
    <a class="needs-link" href={item.href}>
      <span class="needs-title">{item.title}</span>
      <span class="needs-where" data-need-where>
        {#if showEffort && item.effort}<span data-need-effort>{item.effort}</span>{/if}
        {#if showEffort && item.effort && item.phase} / {/if}
        {#if item.phase}<span data-need-phase>{item.phase}</span>{/if}
      </span>
      <span class="meta" title={item.text}>{item.text}</span>
    </a>
    <Button
      type="button"
      variant="outline"
      size="xs"
      class="pointer-coarse:min-h-11"
      title={item.prompt}
      data-copy-prompt
      onclick={() => copyPrompt(item)}
    >
      <span aria-live="polite">{result ? (result.ok ? "Copied" : "Copy failed") : "Copy prompt"}</span>
    </Button>
    {#if result && !result.ok}
      <code class="needs-prompt">{item.prompt}</code>
    {/if}
  </div>
{/each}

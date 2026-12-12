<script lang="ts">
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import CircleAlert from "@lucide/svelte/icons/circle-alert";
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

{#snippet copyAction(item: NeedsYouItem, result: { ok: boolean } | null)}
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
{/snippet}

{#each items as item (keyOf(item))}
  {@const result = copy?.key === keyOf(item) ? copy : null}
  {@const draft = item.kind === "draft-pr-blockers"}
  {@const details = item.details ?? []}
  {@const draftChecksPassed = draft && item.details != null && details.length === 0}
  <div class="lrow needs-row" data-needs={item.id}>
    <span class="needs-kind" data-need-kind={item.kind}>{NEED_KIND_LABELS[item.kind]}</span>
    <a class="needs-link" href={item.href}>
      <span class="needs-title">
        {#if draft && !draftChecksPassed}<CircleAlert size={14} aria-hidden="true" />{/if}
        {item.title}
      </span>
      <span class="needs-where" data-need-where>
        {#if showEffort && item.effort}<span data-need-effort>{item.effort}</span>{/if}
        {#if showEffort && item.effort && item.phase} / {/if}
        {#if item.phase}<span data-need-phase>{item.phase}</span>{/if}
      </span>
      <span class="meta">
        {#if draft && details.length === 1}
          One gate check needs attention.
        {:else if draft && details.length > 1}
          {details.length} gate checks need attention.
        {:else if draft && !draftChecksPassed}
          Review the draft’s gate checks.
        {:else}
          {item.text}
        {/if}
      </span>
    </a>
    {#if draft && !draftChecksPassed}
      <details class="needs-details">
        <summary>View blockers <ChevronDown size={14} aria-hidden="true" /></summary>
        {#if details.length}
          <ul class="needs-checks">
            {#each details as detail, index (index)}
              <li>{detail}</li>
            {/each}
          </ul>
        {:else}
          <p class="needs-checks">{item.text}</p>
        {/if}
        {@render copyAction(item, result)}
      </details>
    {:else}
      {@render copyAction(item, result)}
    {/if}
  </div>
{/each}

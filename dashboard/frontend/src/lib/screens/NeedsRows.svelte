<script lang="ts">
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import CircleAlert from "@lucide/svelte/icons/circle-alert";
  import type { NeedsYouItem } from "../../api-types";
  import { NEED_KIND_LABELS } from "../../needKinds";
  import CopyPrompt from "./CopyPrompt.svelte";

  let { items, showEffort = false }: { items: NeedsYouItem[]; showEffort?: boolean } = $props();
  function keyOf(item: NeedsYouItem): string {
    return `${item.effort}/${item.id}`;
  }
</script>

{#each items as item (keyOf(item))}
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
        <CopyPrompt prompt={item.prompt} />
      </details>
    {:else}
      <CopyPrompt prompt={item.prompt} />
    {/if}
  </div>
{/each}

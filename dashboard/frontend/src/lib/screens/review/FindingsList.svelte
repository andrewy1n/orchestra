<script lang="ts">
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import type { FindingsView } from "./reviewModel";

  let { view }: { view: FindingsView } = $props();
</script>

<div class="findings-list" data-review-findings>
  {#if view.items.length}
    {#each view.items as item, index (index)}
      {@const rest = item.details.filter((detail) => detail !== item.expected && !item.locations.includes(detail))}
      <details class="finding" data-finding data-blocking={item.blocking} open={item.blocking}>
        <summary>
          <ChevronRight class="chev" size={14} aria-hidden="true" />
          <span class="tag" class:blocks={item.blocking || item.tone === "bad"}>{item.tag}</span>
          <span class="text">{item.text}</span>
        </summary>
        <dl>
          {#if item.expected}
            <dt>Expected</dt>
            <dd>{item.expected}</dd>
          {/if}
          {#if item.locations.length}
            <dt>Where</dt>
            <dd><code>{item.locations.join(", ")}</code></dd>
          {/if}
          {#each rest as detail, detailIndex (detailIndex)}
            <dt>Detail</dt>
            <dd>{detail}</dd>
          {/each}
          {#if !item.expected && !item.locations.length && !rest.length}
            <dt>Details</dt>
            <dd>No additional details.</dd>
          {/if}
        </dl>
      </details>
    {/each}
  {:else}
    <p class="finding-empty">Nothing to report.</p>
  {/if}
</div>

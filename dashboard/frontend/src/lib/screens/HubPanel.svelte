<script lang="ts">
  import type { HubItem } from "../../api-types";
  import { firstSentence } from "../../hubText";

  let {
    name,
    label,
    items,
  }: { name: string; label: string; items: HubItem[] } = $props();
</script>

<section class="hub-panel" data-panel={name}>
  <h2 class="hub-panel-head">{label} <span class="hub-count">{items.length}</span></h2>
  <div class="hub-panel-body">
    {#each items as item (item.href)}
      <a class="hub-row hub-row-compact" href={item.href}>
        <span class="hub-main">
          <span class="hub-title" title={item.title}>{firstSentence(item.title, 90)}</span>
          <span class="hub-sub">{item.effort}{#if item.step}{" · "}{item.step}{/if}</span>
        </span>
      </a>
    {/each}
  </div>
</section>

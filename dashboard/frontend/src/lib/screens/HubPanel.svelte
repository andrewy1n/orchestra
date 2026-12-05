<script lang="ts">
  import type { HubItem } from "../../api-types";
  import { firstSentence } from "../../hubText";

  let { items }: { items: HubItem[] } = $props();
</script>

<section class="hub-panel work-attention" data-panel="needs-you">
  <h2 class="hub-panel-head">Needs you <span class="hub-count">{items.length}</span></h2>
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

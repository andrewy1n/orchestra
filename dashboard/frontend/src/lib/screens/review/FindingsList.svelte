<script lang="ts">
  import type { FindingsView } from "./reviewModel";

  let { view }: { view: FindingsView } = $props();
</script>

<section class="finds" data-review-findings>
  <h2>Review <span class="result" data-review-result>{view.heading}</span></h2>
  {#if view.items.length}
    <div class="list">
      {#each view.items as item, index (index)}
        <div class="surface find" data-finding data-blocking={item.blocking}>
          <span class="tag" class:blocks={item.blocking}>{item.tag}</span>
          <div>
            <p>{item.text}</p>
            {#if item.where}<code>{item.where}</code>{/if}
          </div>
        </div>
      {/each}
    </div>
  {/if}
</section>

<style>
  .finds,
  .list {
    display: grid;
    gap: 10px;
  }

  h2 {
    margin: 0;
    font-size: var(--text-base);
    font-weight: 680;
  }

  .result {
    color: var(--text-muted);
    font-size: var(--text-sm);
    font-weight: 500;
  }

  .find {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr);
    gap: 4px 14px;
    padding: 16px 20px;
  }

  .find p {
    margin: 0;
    font-size: var(--text-sm);
    overflow-wrap: anywhere;
  }

  .tag {
    align-self: start;
    padding: 3px 10px;
    border-radius: var(--pill);
    background: color-mix(in oklab, var(--foreground) 6%, transparent);
    font-size: var(--text-xs);
    font-weight: 650;
    white-space: nowrap;
  }

  .tag.blocks {
    background: color-mix(in oklab, var(--fail) 18%, transparent);
    color: var(--fail);
  }

  code {
    color: var(--text-muted);
    font-family: var(--mono);
    font-size: var(--text-xs);
    overflow-wrap: anywhere;
  }
</style>

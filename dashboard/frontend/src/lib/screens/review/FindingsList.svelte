<script lang="ts">
  import type { FindingsView } from "./reviewModel";

  let { view }: { view: FindingsView } = $props();
</script>

<section class="finds" data-review-findings>
  <h2>Review <span class="result" data-review-result>{view.heading}</span></h2>
  {#if view.items.length}
    <div class="list">
      {#each view.items as item, index (index)}
        <details class="surface find" data-finding data-blocking={item.blocking}>
          <summary>
            <span class="tag" class:blocks={item.blocking || item.tone === "bad"}>{item.tag}</span>
            <span>{item.text}</span>
          </summary>
          {#if item.details.length}
            <ul>
              {#each item.details as detail, detailIndex (detailIndex)}
                <li>{detail}</li>
              {/each}
            </ul>
          {:else}
            <p>No additional details.</p>
          {/if}
        </details>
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
    padding: 14px 18px;
    font-size: var(--text-sm);
    overflow-wrap: anywhere;
  }

  summary { cursor: pointer; }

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

</style>

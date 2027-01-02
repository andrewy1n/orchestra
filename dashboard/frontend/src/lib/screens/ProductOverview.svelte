<script lang="ts">
  import Loadable from "$lib/parts/loading/Loadable.svelte";
  import { productSample } from "$lib/parts/loading/samples";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import Status from "$lib/parts/Status.svelte";
  import { product } from "$lib/state/product.svelte";
  import type { ProductEntry } from "../../api-types";
</script>

{#snippet entries(title: string, key: string, items: ProductEntry[])}
  {#if items.length}
    <div class="grid gap-3" data-product-section={key}>
      <SectionHeading {title} />
      <ul class="grid gap-x-7 gap-y-4 sm:grid-cols-2 lg:grid-cols-3">
        {#each items as item (item.subject)}
          <li data-product-item={item.subject}>
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-semibold" data-item-title>{item.title}</span>
              {#if item.status !== "current"}<Status data-item-status>{item.status}</Status>{/if}
            </div>
            <p class="text-sm text-muted-foreground" data-item-description>{item.description}</p>
          </li>
        {/each}
      </ul>
    </div>
  {/if}
{/snippet}

{#if product.error}
  <section class="product-overview" data-product-overview>
    <p class="empty-note" role="alert" data-product-error>{product.error}</p>
  </section>
{:else}
  <Loadable data={product.overview} sample={productSample} label="product overview">
    {#snippet children(overview)}
      <section class="product-overview" data-product-overview>
        {#if overview.statement}
          <div data-product-statement>
            <p data-statement-purpose>{overview.statement.purpose}</p>
          </div>
        {:else}
          <p class="empty-note" data-product-no-statement>No product statement recorded.</p>
        {/if}
        {#if overview.capabilities.length || overview.goals.length}
          <details>
            <summary>About the product</summary>
            <div class="about">
              {#if overview.statement}
                <p data-statement-audience>{overview.statement.audience}</p>
              {/if}
              {@render entries("Capabilities", "capabilities", overview.capabilities)}
              {@render entries("Goals", "goals", overview.goals)}
            </div>
          </details>
        {/if}
      </section>
    {/snippet}
  </Loadable>
{/if}

<style>
  .product-overview {
    display: grid;
    gap: 8px;
    margin-top: -12px;
    font-size: var(--text-sm);
  }

  .about {
    display: grid;
    gap: 20px;
    padding-block: 14px 8px;
  }

  summary {
    width: max-content;
    cursor: pointer;
    font-weight: 550;
  }

  .product-overview [data-statement-purpose] {
    max-width: 80ch;
    color: var(--text-muted);
    white-space: pre-line;
  }

  .product-overview [data-statement-audience] {
    color: var(--text-muted);
    white-space: pre-line;
    max-width: 68ch;
  }

  .product-overview [data-item-description] {
    margin-top: 2px;
    white-space: pre-line;
  }

  @media (pointer: coarse) {
    summary {
      padding-block: 12px;
    }
  }
</style>

<script lang="ts">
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
{:else if product.overview}
  <section class="product-overview" data-product-overview>
    {#if product.overview.statement}
      <div data-product-statement>
        <p data-statement-purpose>{product.overview.statement.purpose}</p>
        <p data-statement-audience>{product.overview.statement.audience}</p>
      </div>
    {:else}
      <p class="empty-note" data-product-no-statement>No product statement recorded.</p>
    {/if}
    {@render entries("Capabilities", "capabilities", product.overview.capabilities)}
    {@render entries("Goals", "goals", product.overview.goals)}
  </section>
{:else}
  <p class="empty-note" role="status">Loading product overview…</p>
{/if}

<style>
  .product-overview {
    display: grid;
    gap: 20px;
  }

  .product-overview [data-statement-purpose] {
    font-size: var(--text-xl);
    line-height: 1.5;
    font-weight: 500;
    white-space: pre-line;
    max-width: 68ch;
  }

  .product-overview [data-statement-audience] {
    margin-top: 8px;
    color: var(--text-muted);
    white-space: pre-line;
    max-width: 68ch;
  }

  .product-overview [data-item-description] {
    margin-top: 2px;
    white-space: pre-line;
  }
</style>

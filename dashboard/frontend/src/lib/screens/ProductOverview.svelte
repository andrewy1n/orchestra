<script lang="ts">
  import { product } from "$lib/state/product.svelte";
  import type { ProductEntry } from "../../api-types";
</script>

{#snippet entries(title: string, key: string, items: ProductEntry[])}
  <div class="rounded-lg border border-[var(--line)] bg-[var(--panel)] p-4" data-product-section={key}>
    <h2 class="ptitle mb-2 text-xs font-semibold tracking-wider uppercase text-muted-foreground">{title}</h2>
    {#if items.length === 0}
      <p class="empty-note" data-product-empty={key}>None recorded.</p>
    {:else}
      <ul class="grid gap-3">
        {#each items as item (item.subject)}
          <li data-product-item={item.subject}>
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-semibold" data-item-title>{item.title}</span>
              <span class="state-chip" data-item-status>{item.status}</span>
            </div>
            <p class="text-sm text-muted-foreground" data-item-description>{item.description}</p>
          </li>
        {/each}
      </ul>
    {/if}
  </div>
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
    <div class="grid gap-4 sm:grid-cols-2">
      {@render entries("Capabilities", "capabilities", product.overview.capabilities)}
      {@render entries("Goals", "goals", product.overview.goals)}
    </div>
  </section>
{:else}
  <p class="empty-note" role="status">Loading product overview…</p>
{/if}

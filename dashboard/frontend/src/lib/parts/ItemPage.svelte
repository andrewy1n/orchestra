<script lang="ts" module>
  export interface PageFact {
    label: string;
    value: string;
    href?: string | null;
  }
</script>

<script lang="ts">
  import ChevronLeft from "@lucide/svelte/icons/chevron-left";
  import type { Snippet } from "svelte";

  let {
    listHref,
    listLabel,
    title,
    facts,
    lead,
    action,
    more,
    heading,
    areaControl,
    children,
    ...rest
  }: {
    listHref: string;
    listLabel: string;
    title: string;
    facts: PageFact[];
    lead?: Snippet;
    action?: Snippet;
    more?: Snippet;
    heading?: Snippet;
    areaControl?: Snippet;
    children: Snippet;
    [key: `data-${string}`]: string | boolean;
  } = $props();
</script>

<article class="page item-page" {...rest}>
  <nav class="crumb" aria-label="Breadcrumb"><a href={listHref}><ChevronLeft size={14} aria-hidden="true" />{listLabel}</a></nav>
  <header class="head">
    {#if heading}{@render heading()}{:else}<h1>{title}</h1>{/if}
    {@render lead?.()}
  </header>
  <aside class="side" aria-label="Details" data-item-side>
    {#if action}<div class="action" data-item-action>{@render action()}</div>{/if}
    <dl class="facts">
      {#each facts as fact (fact.label)}
        <div data-fact={fact.label.toLowerCase()}>
          <dt>{fact.label}</dt>
          <dd>{#if fact.label === "Area" && areaControl}{@render areaControl()}{:else if fact.href}<a class="explorer-link" href={fact.href}>{fact.value}</a>{:else}{fact.value}{/if}</dd>
        </div>
      {/each}
    </dl>
    {#if more}<div class="more">{@render more()}</div>{/if}
  </aside>
  <div class="body">{@render children()}</div>
</article>

<style>
  .item-page {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 11rem;
    grid-template-areas:
      "crumb crumb"
      "head side"
      "body side";
    grid-template-rows: auto auto 1fr;
    column-gap: 44px;
    align-items: start;
    max-width: 65rem;
    margin-inline: auto;
  }

  .crumb {
    grid-area: crumb;
    margin-bottom: 14px;
    font-size: var(--text-xs);
  }

  .crumb a {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    color: var(--text-muted);
  }

  .crumb a:hover {
    color: var(--ink);
  }

  .head {
    grid-area: head;
    display: grid;
    gap: 8px;
    min-width: 0;
  }

  .head h1 {
    font-size: var(--text-2xl);
    text-wrap: balance;
  }

  .body {
    grid-area: body;
    display: grid;
    gap: 24px;
    min-width: 0;
    margin-top: 24px;
    container-type: inline-size;
  }

  .body :global(.section-heading) {
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-weight: 600;
  }

  .more {
    display: grid;
    gap: 2px;
    justify-items: start;
    padding-top: 10px;
    border-top: 1px solid var(--border);
  }

  .side {
    grid-area: side;
    display: grid;
    gap: 18px;
    min-width: 0;
    padding-top: 1px;
  }

  .action {
    display: grid;
    gap: 8px;
  }

  .facts {
    display: grid;
    gap: 11px;
    margin: 0;
    padding-top: 16px;
    border-top: 1px solid var(--border);
  }

  .facts:first-child {
    padding-top: 0;
    border-top: 0;
  }

  .facts dt {
    color: var(--text-muted);
    font-size: var(--text-xs);
  }

  .facts dd {
    margin: 0;
    font-weight: 500;
    overflow-wrap: anywhere;
  }

  @media (width <= 40rem) {
    .item-page {
      grid-template-columns: minmax(0, 1fr);
      grid-template-areas:
        "crumb"
        "head"
        "side"
        "body";
      grid-template-rows: none;
    }

    .side {
      margin-top: 16px;
      gap: 14px;
    }

    .facts {
      grid-template-columns: 1fr 1fr;
    }
  }

  @media (pointer: coarse) {
    .crumb a {
      min-height: 44px;
    }
  }
</style>

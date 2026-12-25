<script lang="ts">
  import type { Snippet } from "svelte";

  let {
    tone,
    icon,
    title,
    facts,
    action,
    href,
  }: {
    tone: "ok" | "run" | "now" | "bad" | "done" | "dim";
    icon: Snippet;
    title: Snippet;
    facts?: Snippet;
    action?: Snippet;
    href?: string;
  } = $props();
</script>

<svelte:element this={href ? "a" : "div"} {href} class="card-row" data-tone={tone}>
  <span class="icon" aria-hidden="true">{@render icon()}</span>
  <div class="text">
    <div class="title">{@render title()}</div>
    {#if facts}<div class="facts">{@render facts()}</div>{/if}
  </div>
  {@render action?.()}
</svelte:element>

<style>
  .card-row {
    --c: var(--text-muted);
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 16px 18px;
    border-radius: var(--surface-radius);
    color: inherit;
    text-decoration: none;
  }

  .card-row[data-tone="ok"] {
    --c: var(--stage-done);
  }

  .card-row[data-tone="run"] {
    --c: var(--build-warning);
  }

  .card-row[data-tone="now"] {
    --c: var(--stage-now-text);
  }

  .card-row[data-tone="bad"] {
    --c: var(--fail);
  }

  .card-row[data-tone="done"] {
    --c: var(--landed);
  }

  a.card-row:focus-visible,
  .title :global(a:focus-visible) {
    outline: 2px solid var(--ring);
    outline-offset: 3px;
  }

  .icon {
    display: grid;
    flex: none;
    place-items: center;
    width: 42px;
    height: 42px;
    border-radius: var(--radius);
    background: color-mix(in oklab, var(--c) 16%, transparent);
    color: var(--c);
  }

  .text {
    display: grid;
    flex: 1;
    gap: 4px;
    min-width: 0;
  }

  .title {
    font-size: var(--text-base);
    line-height: 1.35;
    overflow-wrap: anywhere;
  }

  .title :global(a) {
    color: inherit;
    text-decoration: none;
  }

  .title :global(b) {
    font-weight: 650;
  }

  .title :global(span) {
    color: var(--text-muted);
    white-space: nowrap;
  }

  .title :global(.plain) {
    white-space: normal;
  }

  .title :global(a:hover b),
  a.card-row:hover .title :global(b) {
    text-decoration: underline;
    text-underline-offset: 3px;
  }

  .facts {
    display: flex;
    flex-wrap: wrap;
    gap: 3px 16px;
    color: var(--text-muted);
    font-size: var(--text-sm);
  }

  @media (max-width: 620px) {
    div.card-row {
      flex-wrap: wrap;
    }

    div.card-row > .text {
      flex-basis: calc(100% - 60px);
    }
  }
</style>

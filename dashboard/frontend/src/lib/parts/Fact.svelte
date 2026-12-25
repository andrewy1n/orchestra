<script lang="ts">
  import type { Snippet } from "svelte";

  let {
    tone = "dim",
    icon,
    children,
    ...rest
  }: {
    tone?: "ok" | "run" | "bad" | "done" | "dim";
    icon?: Snippet;
    children: Snippet;
    [key: `data-${string}`]: string | boolean;
  } = $props();
</script>

<span class="fact" data-fact-tone={tone} {...rest}>{@render icon?.()}{@render children()}</span>

<style>
  .fact {
    --f: var(--text-muted);
    display: inline-flex;
    align-items: center;
    gap: 6px;
    white-space: nowrap;
  }

  .fact :global(svg) {
    color: var(--f);
  }

  .fact[data-fact-tone="ok"] {
    --f: var(--stage-done-text);
  }

  .fact[data-fact-tone="run"] {
    --f: var(--build-warning);
  }

  .fact[data-fact-tone="bad"] {
    --f: var(--fail);
  }

  .fact[data-fact-tone="done"] {
    --f: var(--landed);
  }
</style>

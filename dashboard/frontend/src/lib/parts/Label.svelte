<script lang="ts">
  import type { Snippet } from "svelte";
  import type { HTMLAttributes } from "svelte/elements";

  let {
    href,
    tone = "muted",
    children,
    ...rest
  }: { href?: string; tone?: "muted" | "plain"; children: Snippet } & HTMLAttributes<HTMLElement> = $props();
</script>

<svelte:element this={href ? "a" : "span"} {...rest} {href} class="label" data-label-tone={tone}>{@render children()}</svelte:element>

<style>
  .label {
    display: inline-block;
    padding: 2px 9px;
    border-radius: var(--pill);
    background: color-mix(in oklab, var(--foreground) 7%, transparent);
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-weight: 600;
    text-decoration: none;
  }

  .label[data-label-tone="plain"] {
    color: var(--ink);
  }

  a.label:hover {
    text-decoration: underline;
  }
</style>

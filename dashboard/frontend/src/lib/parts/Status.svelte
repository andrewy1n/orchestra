<script lang="ts">
  import type { Snippet } from "svelte";
  import type { HTMLAttributes } from "svelte/elements";

  let {
    tone = "",
    href,
    button = false,
    children,
    ...rest
  }: {
    tone?: "ok" | "now" | "bad" | "warn" | "merged" | "dim" | "";
    href?: string;
    button?: boolean;
    children: Snippet;
  } & HTMLAttributes<HTMLElement> = $props();
</script>

<svelte:element
  this={href ? "a" : button ? "button" : "span"}
  {...rest}
  {href}
  type={button && !href ? "button" : undefined}
  class={["status", rest.class]}
  data-tone={tone}
>{@render children()}</svelte:element>

<style>
  .status {
    display: inline-block;
    flex: none;
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-weight: 600;
    white-space: nowrap;
  }

  .status::first-letter {
    text-transform: uppercase;
  }

  .status :global(svg) {
    display: inline;
    vertical-align: -2px;
  }

  .status[data-tone="ok"] {
    color: var(--stage-done-text);
  }

  .status[data-tone="now"] {
    color: var(--stage-now-text);
  }

  .status[data-tone="merged"] {
    color: var(--ink);
  }

  .status[data-tone="bad"] {
    padding: 2px 9px;
    border-radius: var(--pill);
    background: var(--fail-bg);
    color: var(--fail);
  }

  a.status {
    text-decoration: underline;
    text-decoration-color: color-mix(in srgb, currentColor 45%, transparent);
    text-underline-offset: 3px;
  }

  a.status:hover,
  button.status:hover {
    text-decoration: underline;
    text-decoration-color: currentColor;
    text-underline-offset: 3px;
  }

  @media (pointer: coarse) {
    a.status,
    button.status {
      min-height: 44px;
      align-content: center;
    }
  }
</style>

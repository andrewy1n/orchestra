<script lang="ts" generics="T">
  import type { Snippet } from "svelte";
  import { bones } from "./bones";
  import SampleScope from "./SampleScope.svelte";

  let {
    data,
    sample,
    label,
    layout = "",
    children,
  }: {
    data: T | null | undefined;
    sample: NoInfer<T>;
    label: string;
    layout?: string;
    children: Snippet<[T]>;
  } = $props();
</script>

{#if data === null || data === undefined}
  <p class="sr-only" role="status">Loading {label}…</p>
  <div class="loading" data-loading={label} {@attach bones}>
    <div class={["loading-content", layout]} inert aria-hidden="true">
      <SampleScope>{@render children(sample)}</SampleScope>
    </div>
    <div class="bone-layer" aria-hidden="true"></div>
  </div>
{:else}
  {@render children(data)}
{/if}

<style>
  .loading {
    position: relative;
    animation: loading-appear 1ms 300ms backwards;
  }

  .loading-content {
    filter: grayscale(1);
  }

  .loading-content,
  .loading-content :global(*),
  .loading-content :global(*::before),
  .loading-content :global(*::after) {
    color: transparent !important;
    -webkit-text-fill-color: transparent !important;
    text-decoration-color: transparent !important;
    text-shadow: none !important;
  }

  .loading-content :global(:is(svg, img, video, canvas, iframe, input, select, textarea, [data-slot="button"], [data-bone])) {
    opacity: 0 !important;
  }

  .loading-content :global(*::before),
  .loading-content :global(*::after) {
    opacity: 0.3;
  }

  .loading-content :global(svg[data-drawing]) {
    opacity: 0.3 !important;
  }

  .loading-content :global(svg[data-drawing] text) {
    fill: transparent !important;
  }

  .bone-layer {
    position: absolute;
    inset: 0;
    pointer-events: none;
  }

  .bone-layer :global(.bone) {
    position: absolute;
    border-radius: var(--corner-small);
    background-color: color-mix(in oklab, var(--foreground) 11%, transparent);
    background-image: linear-gradient(
      100deg,
      transparent 40%,
      color-mix(in oklab, var(--foreground) 13%, transparent) 50%,
      transparent 60%
    );
    background-size: 200vw 100%;
    background-attachment: fixed;
  }

  @media (prefers-reduced-motion: no-preference) {
    .bone-layer :global(.bone) {
      animation: bone-sweep 1.6s linear infinite;
    }
  }

  @keyframes -global-bone-sweep {
    from {
      background-position: 0 0;
    }
    to {
      background-position: 200vw 0;
    }
  }

  @keyframes loading-appear {
    from {
      opacity: 0;
    }
  }
</style>

<script lang="ts">
  import ArrowDown from "@lucide/svelte/icons/arrow-down";
  import { type Snippet, untrack } from "svelte";
  import { Button } from "$lib/components/ui/button/index.js";

  let { active, resetKey, children }: { active: boolean; resetKey: string; children: Snippet } = $props();

  const NEAR_END_PX = 40;
  let box = $state<HTMLElement>();
  let content = $state<HTMLElement>();
  let following = $state(false);

  function toEnd(): void {
    if (box) box.scrollTop = box.scrollHeight;
  }

  let seenKey: string | undefined;

  $effect(() => {
    const key = resetKey;
    if (key === seenKey) return;
    seenKey = key;
    untrack(() => {
      following = active;
      if (active) toEnd();
      else if (box) box.scrollTop = 0;
    });
  });

  $effect(() => {
    if (!active || !content) return;
    const observer = new ResizeObserver(() => {
      if (following) toEnd();
    });
    observer.observe(content);
    return () => observer.disconnect();
  });

  function onscroll(): void {
    if (box) following = active && box.scrollHeight - box.scrollTop - box.clientHeight < NEAR_END_PX;
  }

  function follow(): void {
    following = true;
    toEnd();
  }
</script>

<div class="wrap">
  <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
  <!-- biome-ignore lint/a11y/noNoninteractiveTabindex: a scrollable panel must be keyboard reachable -->
  <section class="box" bind:this={box} {onscroll} tabindex="0" aria-label="Step detail">
    <div bind:this={content}>{@render children()}</div>
  </section>
  {#if active && !following}
    <div class="jump"><Button size="sm" variant="secondary" onclick={follow}><ArrowDown /> Follow live</Button></div>
  {/if}
</div>

<style>
  .wrap { position: relative; display: flex; flex: 1; min-width: 0; min-height: 0; }
  .box { flex: 1; min-width: 0; overflow: auto; padding: 18px 22px; overflow-anchor: none; }
  .jump { position: absolute; right: 22px; bottom: 16px; border-radius: var(--corner); box-shadow: var(--lift-panel); }
</style>

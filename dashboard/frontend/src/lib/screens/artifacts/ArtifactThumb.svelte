<script lang="ts">
  import { inSample } from "$lib/parts/loading/scope";
  import ArtifactPreview from "./ArtifactPreview.svelte";
  import type { PreviewArtifact } from "./formats";

  let { artifact }: { artifact: PreviewArtifact } = $props();
  let target = $state<HTMLDivElement>();
  let visible = $state(false);
  const sample = inSample();

  $effect(() => {
    if (sample || !target || visible) return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) visible = true;
    });
    observer.observe(target);
    return () => observer.disconnect();
  });
</script>

<div class="min-w-0" bind:this={target}>
  {#if visible}
    <ArtifactPreview {artifact} thumbnail />
  {:else}
    <div class="h-32 bg-muted" data-bone></div>
  {/if}
</div>

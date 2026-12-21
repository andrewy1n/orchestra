<script lang="ts">
  import { md } from "$lib/state/refs";
  import { hasDiagram, renderDiagrams } from "../../../diagrams";
  import type { RefContext } from "../../../links";
  import { currentTheme, observeTheme } from "../../../theme";

  let { body, linkCtx }: { body: string; linkCtx: RefContext | null } = $props();

  let node = $state<HTMLElement>();
  let theme = $state(currentTheme());
  const html = $derived(md(body, linkCtx));

  $effect(() => observeTheme((next) => (theme = next)));

  $effect(() => {
    const target = node;
    const current = theme;
    if (target && hasDiagram(html)) void renderDiagrams(target, current);
  });
</script>

<div class="md text-sm" bind:this={node}>{@html html}</div>

<script lang="ts">
  import type { Snippet } from "svelte";
  import type { HTMLAttributes } from "svelte/elements";
  import type { PhaseRow } from "../../types";
  import MilestoneBranch from "./MilestoneBranch.svelte";

  let {
    effort,
    phases,
    label,
    open,
    head,
    ...rest
  }: {
    effort: string;
    phases: PhaseRow[];
    label: string;
    open: boolean;
    head?: Snippet;
  } & HTMLAttributes<HTMLElement> = $props();
</script>

<article {...rest} class="surface branch-card" class:open>
  {#if head}<header>{@render head()}</header>{/if}
  <MilestoneBranch {effort} {phases} {label} />
</article>

<style>
  .branch-card {
    overflow: hidden;
    padding-top: 14px;
  }

  .branch-card.open {
    background: linear-gradient(
      180deg,
      color-mix(in oklab, var(--stage-now) 10%, var(--card)),
      var(--card) 80%
    );
  }

  header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px 14px;
    padding: 4px 20px 18px;
  }
</style>

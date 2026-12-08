<script lang="ts">
  import type { RefContext } from "../../../links";
  import ArtifactViewer from "./ArtifactViewer.svelte";
  import type { ArtifactView } from "./artifactModel";

  let { artifacts, linkCtx }: { artifacts: ArtifactView[]; linkCtx: RefContext | null } = $props();

  let openPath = $state("");
  const open = $derived(artifacts.find((item) => item.path === openPath) ?? null);
</script>

<div class="flex flex-col gap-2" data-artifact-list>
  <div class="flex flex-wrap gap-2">
    {#each artifacts as item (item.path)}
      <button
        type="button"
        class="rounded-md border bg-muted px-2.5 py-0.5 text-xs pointer-coarse:min-h-11"
        aria-pressed={openPath === item.path}
        data-artifact-button={item.path}
        onclick={() => (openPath = openPath === item.path ? "" : item.path)}
      >
        {item.name}{item.kind === "html" ? " ↗ sandboxed" : ""}
      </button>
    {/each}
  </div>
  {#if open}
    <ArtifactViewer artifact={open} {linkCtx} />
  {/if}
</div>

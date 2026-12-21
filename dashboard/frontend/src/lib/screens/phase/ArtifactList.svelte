<script lang="ts">
  import type { RefContext } from "../../../links";
  import ArtifactViewer from "./ArtifactViewer.svelte";
  import type { ArtifactView } from "./artifactModel";
  import type { PinRow } from "./contractModel";

  let {
    artifacts,
    linkCtx,
    pins = [],
  }: { artifacts: ArtifactView[]; linkCtx: RefContext | null; pins?: PinRow[] } = $props();

  let openPath = $state("");
  const open = $derived(artifacts.find((item) => item.path === openPath) ?? null);
</script>

<div class="flex flex-col gap-2" data-artifact-list>
  {#if pins.length}
    <ul class="m-0 flex list-none flex-col p-0">
      {#each pins as pin (pin.revision)}
        <li class="flex flex-wrap items-center gap-x-3 gap-y-1 border-t py-2 first:border-t-0" data-artifact-pin={pin.revision}>
          <a class="font-semibold underline" href={pin.href} data-pin-open>{pin.title}</a>
          <span class="text-xs uppercase text-muted-foreground">{pin.format}</span>
          {#if pin.newer}
            <span class="text-xs text-muted-foreground" data-pin-newer>
              {pin.latestOrdinal === null ? "A newer revision exists" : `r${pin.latestOrdinal} is newer`}
            </span>
            <a class="text-xs underline" href={pin.compareHref} data-pin-compare>Compare with latest</a>
          {/if}
        </li>
      {/each}
    </ul>
  {/if}
  <div class="flex flex-wrap gap-2">
    {#each artifacts as item (item.path)}
      <button
        type="button"
        class="rounded-md border bg-muted px-2.5 py-0.5 text-xs pointer-coarse:min-h-11"
        aria-pressed={openPath === item.path}
        data-artifact-button={item.path}
        onclick={() => (openPath = openPath === item.path ? "" : item.path)}
      >
        {item.title}
      </button>
    {/each}
  </div>
  {#if open}
    <ArtifactViewer artifact={open} {linkCtx} />
  {/if}
</div>

<script lang="ts">
  import { onMount } from "svelte";

  let { screen }: { screen: "work" | "ideas" | "phase" } = $props();
  let visible = $state(false);
  const slots = [0, 1, 2];

  onMount(() => {
    const timer = window.setTimeout(() => (visible = true), 160);
    return () => window.clearTimeout(timer);
  });
</script>

<p class="sr-only" role="status">Loading {screen === "work" ? "work" : screen === "ideas" ? "ideas" : "phase"}…</p>

<div class="loading-skeleton" class:visible aria-hidden="true" data-loading-skeleton={screen}>
  {#if screen === "work"}
    <div class="work-board has-attention">
      <div class="skeleton-rows">
        {#each slots.slice(0, 2) as slot (slot)}
          <div class="skeleton-row">
            <span class="skeleton-line skeleton-short"></span>
            <span class="skeleton-line skeleton-title"></span>
            <span class="skeleton-stages">
              {#each [0, 1, 2, 3, 4, 5] as stage (stage)}
                <span class="skeleton-line"></span>
              {/each}
            </span>
            <span class="skeleton-line skeleton-medium"></span>
          </div>
        {/each}
      </div>
      <div class="skeleton-rows">
        <span class="skeleton-line skeleton-title"></span>
        {#each slots.slice(0, 2) as slot (slot)}
          <div class="skeleton-row">
            <span class="skeleton-line skeleton-medium"></span>
            <span class="skeleton-line skeleton-short"></span>
          </div>
        {/each}
      </div>
    </div>
  {:else if screen === "ideas"}
    <span class="skeleton-line skeleton-control"></span>
    <div class="idea-browser">
      <div class="ideas-area-index">
        {#each slots as slot (slot)}
          <span class="skeleton-line skeleton-title"></span>
        {/each}
      </div>
      <div class="ideas-groups">
        {#each slots as slot (slot)}
          <div class="ideas-group">
            <span class="skeleton-line skeleton-short"></span>
            <div class="surface">
              <div class="skeleton-row"><span class="skeleton-line skeleton-title"></span></div>
              <div class="skeleton-row"><span class="skeleton-line skeleton-medium"></span></div>
            </div>
          </div>
        {/each}
      </div>
    </div>
  {:else}
    <div class="skeleton-rows">
      <span class="skeleton-line skeleton-title"></span>
      <div class="skeleton-row border rounded-lg">
        <span class="skeleton-stages">
          {#each [0, 1, 2, 3, 4, 5] as stage (stage)}
            <span class="skeleton-line"></span>
          {/each}
        </span>
        <span class="skeleton-line skeleton-medium"></span>
      </div>
      <span class="skeleton-line skeleton-control skeleton-medium"></span>
      <div class="skeleton-row border rounded-lg">
        {#each slots as slot (slot)}
          <span class="skeleton-line skeleton-title"></span>
        {/each}
      </div>
    </div>
  {/if}
</div>

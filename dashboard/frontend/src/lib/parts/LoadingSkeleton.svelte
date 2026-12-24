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
          <div class="surface skeleton-row">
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
          <div class="surface skeleton-row">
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
      <div class="surface skeleton-row">
        <span class="skeleton-stages">
          {#each [0, 1, 2, 3, 4, 5] as stage (stage)}
            <span class="skeleton-line"></span>
          {/each}
        </span>
        <span class="skeleton-line skeleton-medium"></span>
      </div>
      <span class="skeleton-line skeleton-control skeleton-medium"></span>
      <div class="surface skeleton-row">
        {#each slots as slot (slot)}
          <span class="skeleton-line skeleton-title"></span>
        {/each}
      </div>
    </div>
  {/if}
</div>

<style>
  .loading-skeleton {
    display: grid;
    gap: 16px;
    visibility: hidden;
  }

  .loading-skeleton.visible {
    visibility: visible;
  }

  .skeleton-rows,
  .skeleton-row {
    display: grid;
    gap: 10px;
    min-width: 0;
  }

  .skeleton-row {
    padding: 18px 22px;
  }

  .skeleton-line {
    display: block;
    width: 100%;
    height: 0.7rem;
    border-radius: var(--corner-small);
    background: var(--line);
  }

  .skeleton-title {
    width: 68%;
    height: 1rem;
  }

  .skeleton-short {
    width: min(7rem, 45%);
  }

  .skeleton-medium {
    width: 48%;
  }

  .skeleton-control {
    height: 2.25rem;
  }

  .skeleton-stages {
    display: grid;
    grid-template-columns: repeat(6, minmax(0, 1fr));
    gap: 5px;
  }

  .skeleton-stages .skeleton-line {
    height: 4px;
  }

  @keyframes dashboard-skeleton-pulse {
    from {
      opacity: 0.65;
    }
    to {
      opacity: 1;
    }
  }

  @media (prefers-reduced-motion: no-preference) {
    .loading-skeleton.visible .skeleton-line {
      animation: dashboard-skeleton-pulse 1.1s ease-in-out 2 alternate;
    }
  }
</style>

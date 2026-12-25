<script lang="ts">
  import Breadcrumb from "./Breadcrumb.svelte";
  import ProjectSelector from "./ProjectSelector.svelte";
</script>

<header class="topbar">
  <div class="project"><ProjectSelector /></div>
  <div class="crumbs" aria-live="polite"><Breadcrumb /></div>
</header>

<style>
  .topbar {
    display: flex;
    grid-area: top;
    flex-wrap: wrap;
    align-items: center;
    column-gap: 16px;
    min-width: 0;
    padding: 0 clamp(18px, 3.2vw, 44px);
  }

  .project {
    display: flex;
    min-width: 0;
  }

  .project:not(:has(:global(*))) {
    display: none;
  }

  .project > :global(.project-trigger) {
    margin-block: 10px 6px;
  }

  .crumbs {
    flex: 1 1 14rem;
    min-width: 0;
    padding-top: 4px;
    color: var(--text-muted);
    font-size: var(--text-xs);
  }

  .crumbs:empty {
    display: none;
  }

  @media (max-width: 37.5rem) {
    .topbar {
      display: contents;
    }

    .project {
      grid-area: project;
    }

    .crumbs {
      grid-area: crumbs;
      padding: 0 16px;
    }
  }
</style>

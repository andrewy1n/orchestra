<script lang="ts">
  import LoadingLines from "$lib/parts/loading/LoadingLines.svelte";
  import { bindArtifacts } from "$lib/state/artifacts.svelte";
  import ArtifactCompare from "./ArtifactCompare.svelte";
  import ArtifactLibrary from "./ArtifactLibrary.svelte";
  import ArtifactRail from "./ArtifactRail.svelte";
  import ArtifactRevision from "./ArtifactRevision.svelte";

  const artifacts = bindArtifacts();
  let page = $state<HTMLElement>();
  const route = $derived(artifacts.route);
  const history = $derived(artifacts.history.data);
  const latest = $derived(history?.find((entry) => entry.latest));
  const revision = $derived(route.kind === "revision" && route.revision
    ? history?.find((entry) => entry.summary.id === route.revision)
    : latest);
</script>

{#if route.kind === "library"}
  <div class="page min-w-0 space-y-4.5 [overflow-wrap:anywhere]">
    <ArtifactLibrary entries={artifacts.library.data} error={artifacts.library.error} />
  </div>
{:else if route.kind === "invalid"}
  <p role="alert" class="error-note">Unknown artifact route {route.path}.</p>
{:else}
  <div class="artifact-layout">
    <ArtifactRail onOpen={() => page?.focus({ preventScroll: true })} />
    <div bind:this={page} tabindex="-1" class="artifact-page outline-none flex min-w-0 flex-col gap-3 [overflow-wrap:anywhere]">
      {#if artifacts.history.missing}
        <p role="alert" class="error-note">Artifact "{route.subject}" was not found.</p>
      {:else if artifacts.history.error}
        <p role="alert" class="error-note">Could not load artifact "{route.subject}". {artifacts.history.error}</p>
      {:else if !history}
        <LoadingLines label="artifact history" lines={4} card />
      {:else if !latest}
        <p role="alert" class="error-note">Artifact "{route.subject}" was not found.</p>
      {:else if route.kind === "revision"}
        {#if revision}
          {#key route.subject}
            <ArtifactRevision subject={route.subject} {revision} {latest} {history} />
          {/key}
        {:else}
          <p role="alert" class="error-note">Revision "{route.revision}" was not found for artifact "{route.subject}".</p>
        {/if}
      {:else}
        {@const base = history.find((entry) => entry.summary.id === route.base)}
        {@const head = history.find((entry) => entry.summary.id === route.head)}
        {#if !base || !head}
          <p role="alert" class="error-note">Revision "{!base ? route.base : route.head}" was not found for artifact "{route.subject}".</p>
        {:else if artifacts.comparison.error}
          <p role="alert" class="error-note">Could not compare "{route.base}" with "{route.head}". {artifacts.comparison.error}</p>
        {:else if artifacts.comparison.data}
          {#key `${artifacts.comparison.data.base.id}/${artifacts.comparison.data.head.id}`}
            <ArtifactCompare comparison={artifacts.comparison.data} {base} {head} {history} />
          {/key}
        {:else}
          <LoadingLines label="comparison" lines={4} card />
        {/if}
      {/if}
    </div>
  </div>
{/if}

<style>
  :global(.main .artifact-page h1) {
    margin: 0;
    font-size: var(--text-base);
    letter-spacing: normal;
  }

  .artifact-layout {
    display: grid;
    grid-template-columns: clamp(200px, 18vw, 248px) minmax(0, 1fr);
    height: 100%;
  }

  .artifact-page {
    min-width: 0;
    overflow-y: auto;
    padding: 16px 20px;
  }

  @media (max-width: 56.25rem) {
    .artifact-layout {
      display: block;
      height: auto;
    }

    .artifact-page {
      overflow: visible;
    }
  }
</style>

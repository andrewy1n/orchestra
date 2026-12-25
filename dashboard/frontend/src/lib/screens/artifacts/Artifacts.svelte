<script lang="ts">
  import { bindArtifacts } from "$lib/state/artifacts.svelte";
  import ArtifactCompare from "./ArtifactCompare.svelte";
  import ArtifactLibrary from "./ArtifactLibrary.svelte";
  import ArtifactRevision from "./ArtifactRevision.svelte";

  const state = bindArtifacts();
  const route = $derived(state.route);
  const history = $derived(state.history.data);
  const latest = $derived(history?.find((entry) => entry.latest));
  const revision = $derived(route.kind === "revision" && route.revision
    ? history?.find((entry) => entry.summary.id === route.revision)
    : latest);
</script>

<div class={route.kind === "library"
  ? "page min-w-0 space-y-4.5 [overflow-wrap:anywhere]"
  : "artifact-page flex h-full min-w-0 flex-col gap-3 [overflow-wrap:anywhere]"}>
  {#if route.kind === "library"}
    <ArtifactLibrary entries={state.library.data} error={state.library.error} />
  {:else}
    {#if route.kind === "invalid"}
      <p role="alert" class="error-note">Unknown artifact route {route.path}.</p>
    {:else if state.history.missing}
      <p role="alert" class="error-note">Artifact "{route.subject}" was not found.</p>
    {:else if state.history.error}
      <p role="alert" class="error-note">Could not load artifact "{route.subject}". {state.history.error}</p>
    {:else if !history}
      <p role="status">Loading artifact history…</p>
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
      {:else if state.comparison.error}
        <p role="alert" class="error-note">Could not compare "{route.base}" with "{route.head}". {state.comparison.error}</p>
      {:else if state.comparison.data}
        {#key `${state.comparison.data.base.id}/${state.comparison.data.head.id}`}
          <ArtifactCompare comparison={state.comparison.data} {base} {head} {history} />
        {/key}
      {:else}
        <p role="status">Loading comparison…</p>
      {/if}
    {/if}
  {/if}
</div>

<style>
  :global(.main .artifact-page h1) {
    margin: 0;
    font-size: var(--text-base);
    letter-spacing: normal;
  }
</style>

<script lang="ts">
  import { bindArtifacts } from "$lib/state/artifacts.svelte";
  import { artifactHref } from "../../../router";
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

<div class="mx-auto w-full min-w-0 max-w-[1180px] space-y-4 [overflow-wrap:anywhere]">
  {#if route.kind === "library"}
    <ArtifactLibrary entries={state.library.data} error={state.library.error} />
  {:else}
    <nav aria-label="Artifact navigation" class="flex flex-wrap gap-x-2 text-sm">
      <a class="underline" href={artifactHref()}>Artifacts</a>
      {#if route.kind !== "invalid"}
        <span aria-hidden="true">/</span>
        <a class="underline" href={artifactHref(route.subject)}>{route.subject}</a>
      {/if}
    </nav>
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
          <ArtifactCompare comparison={state.comparison.data} {base} {head} />
        {/key}
      {:else}
        <p role="status">Loading comparison…</p>
      {/if}
    {/if}
  {/if}
</div>

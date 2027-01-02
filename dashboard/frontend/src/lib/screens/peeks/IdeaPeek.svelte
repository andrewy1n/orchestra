<script lang="ts">
  import LoadingLines from "$lib/parts/loading/LoadingLines.svelte";
  import { getJson } from "../../../api";
  import type { IdeaDetail } from "../../../api-types";
  import { renderMarkdown } from "../../../markdown";

  let { subject }: { subject: string } = $props();

  const loading = $derived(
    getJson<IdeaDetail>(`ideas/${encodeURIComponent(subject)}`).then((idea) => idea.problem || idea.question),
  );
</script>

<div class="peek-body" data-idea-peek={subject}>
  {#await loading}
    <LoadingLines label="idea" />
  {:then detail}
    {#if detail}
      <div class="md is-clamped">{@html renderMarkdown(detail, null)}</div>
    {:else}
      <p class="peek-label">This idea has no more detail.</p>
    {/if}
  {:catch error}
    <p class="error-note m-0" role="alert">Could not load the idea. {error instanceof Error ? error.message : error}</p>
  {/await}
</div>

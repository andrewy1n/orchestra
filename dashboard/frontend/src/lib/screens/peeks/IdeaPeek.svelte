<script lang="ts">
  import { linkContext, md } from "$lib/state/refs";
  import { getJson } from "../../../api";
  import type { BacklogResponse } from "../../../api-types";
  import { ideaDetail } from "../../../ideas";

  let { effort, id }: { effort: string; id: string } = $props();

  const loading = $derived(
    getJson<BacklogResponse>(`backlog?${new URLSearchParams({ effort, id })}`).then(({ item }) => ideaDetail(item.text, item.body)),
  );
</script>

<div class="peek-body" data-idea-peek={id}>
  {#await loading}
    <p class="peek-label" role="status">Loading…</p>
  {:then detail}
    {#if detail}
      <div class="md is-clamped">{@html md(detail, linkContext(effort, null, null))}</div>
    {:else}
      <p class="peek-label">This idea has no more detail.</p>
    {/if}
  {:catch error}
    <p class="error-note m-0" role="alert">Could not load the idea. {error instanceof Error ? error.message : error}</p>
  {/await}
</div>

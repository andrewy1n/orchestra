<script lang="ts">
  import { inSample } from "$lib/parts/loading/scope";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import { artifactLibrary } from "$lib/state/artifacts.svelte";
  import { artifactHref } from "../../../router";
  import { libraryHref, linkedArtifacts } from "./libraryModel";

  let { kind, name }: { kind: "effort" | "idea"; name: string } = $props();

  const sample = inSample();
  const library = artifactLibrary(() => !sample && name !== "");
  const linked = $derived(linkedArtifacts(library.data ?? [], kind, name));
</script>

{#if library.error}
  <p class="error-note m-0 text-sm" data-linked-artifacts-error={kind}>Artifacts did not load: {library.error}</p>
{:else if linked.length}
  <section class="flex flex-col gap-1 text-sm" data-linked-artifacts={kind}>
    <SectionHeading title="Artifacts" />
    <a class="hover:underline" href={libraryHref({ q: "", format: "", context: kind, contextSubject: name, view: "list" })}>View in artifact library</a>
    <ul class="m-0 flex list-none flex-col gap-1 p-0">
      {#each linked as entry (entry.subject)}
        <li class="flex flex-wrap items-baseline gap-x-3" data-linked-artifact={entry.subject}>
          <a class="hover:underline" href={artifactHref(entry.subject)}>{entry.latest.title}</a>
          <span class="text-xs uppercase text-muted-foreground">{entry.latest.format}</span>
          <span class="text-xs text-muted-foreground">{entry.revision_count} {entry.revision_count === 1 ? "revision" : "revisions"}</span>
        </li>
      {/each}
    </ul>
  </section>
{/if}

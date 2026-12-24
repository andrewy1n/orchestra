<script lang="ts">
  import { artifactPreview } from "$lib/state/artifacts.svelte";
  import type { ArtifactLibraryEntry } from "../../../api-types";
  import ArtifactPreview from "./ArtifactPreview.svelte";

  let { entry }: { entry: ArtifactLibraryEntry } = $props();

  const links = $derived([
    ...new Set([...entry.efforts, ...entry.phases, ...entry.pinned_by.map((pin) => pin.phase), ...entry.ideas]),
  ]);
</script>

<div class="peek-body" data-artifact-peek={entry.subject}>
  <ArtifactPreview artifact={artifactPreview(entry.latest)} thumbnail large />
  <p class="peek-label">
    {entry.revision_count} {entry.revision_count === 1 ? "revision" : "revisions"}{links.length ? `, used by ${links.join(", ")}` : ""}
  </p>
</div>

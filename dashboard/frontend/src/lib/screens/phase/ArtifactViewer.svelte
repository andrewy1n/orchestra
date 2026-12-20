<script lang="ts">
  import type { RefContext } from "../../../links";
  import { type ArtifactView, diagramFence } from "./artifactModel";
  import MarkdownBlock from "./MarkdownBlock.svelte";

  let { artifact, linkCtx }: { artifact: ArtifactView; linkCtx: RefContext | null } = $props();

  let text = $state("");
  let error = $state("");

  async function imageFailed(url: string) {
    try {
      const response = await fetch(url);
      error = response.ok
        ? `GET ${url} failed: the response is not a readable image`
        : `GET ${url} failed: ${response.status}`;
    } catch (err: unknown) {
      error = `GET ${url} failed: ${err instanceof Error ? err.message : String(err)}`;
    }
  }

  $effect(() => {
    const { url, kind } = artifact;
    text = "";
    error = "";
    if (kind === "html" || kind === "image") return;
    let cancelled = false;
    fetch(url)
      .then((response) => {
        if (!response.ok) throw new Error(`GET ${url} failed: ${response.status}`);
        return response.text();
      })
      .then((body) => {
        if (!cancelled) text = body;
      })
      .catch((err: unknown) => {
        if (!cancelled) error = err instanceof Error ? err.message : String(err);
      });
    return () => {
      cancelled = true;
    };
  });
</script>

<div class="min-w-0" data-artifact-view={artifact.path}>
  {#if artifact.kind === "html"}
    <iframe
      class="h-96 w-full rounded-md border bg-white"
      title={artifact.name}
      sandbox="allow-scripts"
      src={artifact.url}
    ></iframe>
  {:else if error}
    <p class="error-note m-0 text-sm">{error}</p>
  {:else if artifact.kind === "image"}
    <img
      class="max-h-96 max-w-full rounded-md border bg-white object-contain"
      alt={artifact.name}
      src={artifact.url}
      onerror={() => imageFailed(artifact.url)}
    />
  {:else if artifact.kind === "markdown"}
    <MarkdownBlock body={text} {linkCtx} />
  {:else if artifact.kind === "diagram"}
    <MarkdownBlock body={diagramFence(text)} {linkCtx} />
  {:else}
    <pre class="m-0 max-h-96 overflow-auto rounded-md bg-muted p-2 font-mono text-xs">{text}</pre>
  {/if}
</div>

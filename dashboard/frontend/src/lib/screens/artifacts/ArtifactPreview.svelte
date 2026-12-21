<script lang="ts">
  import { tick } from "svelte";
  import type { RefContext } from "../../../links";
  import { currentTheme, observeTheme, type Theme } from "../../../theme";
  import ArtifactMarkdown from "./ArtifactMarkdown.svelte";
  import { loadContent, message } from "./content";
  import { artifactFormat, type PreviewArtifact, previewOptions } from "./formats";

  let {
    artifact,
    thumbnail = false,
    linkCtx = null,
  }: {
    artifact: PreviewArtifact;
    thumbnail?: boolean;
    linkCtx?: RefContext | null;
  } = $props();

  const format = $derived(artifactFormat(artifact.format));
  const options = $derived(format && previewOptions(format));
  const title = $derived(artifact.title ?? artifact.id);
  let result = $state<{ id: string; url: string; format: string; theme?: Theme; content?: Awaited<ReturnType<typeof loadContent>>; imageUrl?: string; error?: string }>();
  const current = $derived(result?.id === artifact.id && result.url === artifact.url && result.format === artifact.format ? result : undefined);
  const content = $derived(current?.content);
  const sourceText = $derived(content && "source" in content ? content.source : undefined);
  const error = $derived(
    format ? current?.error ?? (content?.kind === "failed" ? content.error : undefined)
      : `Unsupported format "${artifact.format}".`,
  );
  let source = $state(false);
  let zoom = $state(1);
  let dialog = $state<HTMLDialogElement>();
  let fullscreenButton = $state<HTMLButtonElement>();
  let closeButton = $state<HTMLButtonElement>();
  let fullscreen = $state(false);
  let copyStatus = $state("");
  let theme = $state(currentTheme());
  let pixelated = $state(false);
  let natural = $state<{ width: number; height: number }>();
  let stageWidth = $state(0);
  let stageHeight = $state(0);
  const drawn = $derived.by(() => {
    if (!natural?.width || !natural.height || !stageWidth || !stageHeight) return undefined;
    const scale = Math.min(stageWidth / natural.width, stageHeight / natural.height);
    return { width: natural.width * scale, height: natural.height * scale };
  });

  $effect(() => observeTheme((next) => (theme = next)));

  $effect(() => {
    const { url, id, format: name } = artifact;
    const selection = artifactFormat(name);
    const drawTheme = selection === "mermaid" ? theme : undefined;
    const controller = new AbortController();
    let objectUrl: string | undefined;
    source = false;
    zoom = 1;
    pixelated = false;
    natural = undefined;
    copyStatus = "";
    if (selection) {
      void loadContent(selection, url, controller.signal)
        .then((content) => {
          if (controller.signal.aborted) return;
          if (content.kind === "image") objectUrl = URL.createObjectURL(content.image);
          result = { id, url, format: name, theme: drawTheme, content, imageUrl: objectUrl };
        })
        .catch((cause: unknown) => {
          if (!controller.signal.aborted) result = { id, url, format: name, error: message(cause) };
        });
    }
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  });

  async function copyRef() {
    const id = artifact.id;
    try {
      await navigator.clipboard.writeText(id);
      if (artifact.id === id) copyStatus = "Reference copied";
    } catch (cause: unknown) {
      if (artifact.id === id) copyStatus = `Copy failed: ${message(cause)}`;
    }
  }

  async function openFullscreen() {
    dialog?.showModal();
    fullscreen = true;
    await tick();
    closeButton?.focus();
  }

  async function closeFullscreen() {
    fullscreen = false;
    await tick();
    fullscreenButton?.focus();
  }
</script>

{#snippet controls()}
  {#if content && "sourceError" in content}
    <p class="error-note m-0 text-xs" role="alert">{artifact.id}: {content.sourceError}</p>
  {:else if options?.source && sourceText !== undefined}
    <fieldset aria-label="Artifact view">
      <button type="button" aria-pressed={!source} onclick={() => (source = false)}>Preview</button>
      <button type="button" aria-pressed={source} onclick={() => (source = true)}>Source</button>
    </fieldset>
  {/if}
  {#if options?.zoom && !source}
    <fieldset class="flex items-center gap-1" aria-label="Zoom">
      <button type="button" aria-label="Zoom out" disabled={zoom <= 0.25} onclick={() => (zoom = Math.max(0.25, zoom / 1.25))}>−</button>
      <output aria-label="Zoom level">{Math.round(zoom * 100)}%</output>
      <button type="button" aria-label="Zoom in" disabled={zoom >= 4} onclick={() => (zoom = Math.min(4, zoom * 1.25))}>+</button>
      <button type="button" onclick={() => (zoom = 1)}>Fit</button>
    </fieldset>
  {/if}
{/snippet}

{#snippet stage()}
  {#if source && sourceText !== undefined}
    <pre>{sourceText}</pre>
  {:else if error}
    <p class="error-note m-0 p-2 text-sm" role="alert">{artifact.id}: {error}</p>
  {:else if content}
    {#if thumbnail && (content.kind === "markdown" || content.kind === "text")}
      <pre>{content.source.split("\n", 6).join("\n")}</pre>
    {:else if content.kind === "markdown"}
      <ArtifactMarkdown source={content.source} {linkCtx} />
    {:else if content.kind === "text"}
      <pre>{content.preview}</pre>
    {:else if content.kind === "html"}
      <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keep thumbnail frames out of the tab order.) -->
      <iframe {title} tabindex={thumbnail ? -1 : undefined} sandbox="allow-scripts" src={artifact.url} style:zoom={thumbnail ? 0.35 : zoom} style:width={thumbnail ? undefined : `${100 * Math.max(1, zoom)}%`}></iframe>
    {:else if content.kind === "image"}
      <div class="image-stage" bind:clientWidth={stageWidth} bind:clientHeight={stageHeight}>
        <img
          alt={title}
          src={current?.imageUrl}
          data-diagram={current?.theme}
          class:pixelated={pixelated}
          class:unsized={!drawn}
          style:width={drawn && `${drawn.width * (thumbnail ? 1 : zoom)}px`}
          style:height={drawn && `${drawn.height * (thumbnail ? 1 : zoom)}px`}
          onload={(event) => {
            const image = event.currentTarget as HTMLImageElement;
            natural = { width: image.naturalWidth, height: image.naturalHeight };
            pixelated = format !== "svg" && format !== "mermaid" && Math.max(natural.width, natural.height) <= 64;
          }}
          onerror={() => { if (current) current.error = "Image decode failed"; }}
        />
      </div>
    {/if}
  {:else}
    <p class="m-0 p-2 text-sm" role="status">Loading preview</p>
  {/if}
{/snippet}

{#if thumbnail}
  <div class="thumbnail relative h-32 overflow-hidden bg-muted">
    {@render stage()}
  </div>
{:else}
  <div class="min-w-0">
    {#if !fullscreen}
      <div class="toolbar">
        {@render controls()}
        <button type="button" bind:this={fullscreenButton} onclick={openFullscreen}>Fullscreen</button>
        <button type="button" onclick={copyRef}>Copy ref</button>
        <span class="text-xs" role="status">{copyStatus}</span>
      </div>
      <div class="stage">{@render stage()}</div>
    {/if}
    <dialog aria-label={`Fullscreen preview of ${title}`} bind:this={dialog} onclose={closeFullscreen}>
      {#if fullscreen}
        <div class="toolbar">
          <strong class="min-w-0 break-all text-sm">{title}</strong>
          {@render controls()}
          <button type="button" bind:this={closeButton} onclick={() => dialog?.close()}>Close</button>
        </div>
        <div class="stage fullscreen-stage">{@render stage()}</div>
      {/if}
    </dialog>
  </div>
{/if}

<style>
  .toolbar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.5rem;
  }
  button {
    border: 1px solid var(--border);
    border-radius: 0.375rem;
    padding: 0.25rem 0.5rem;
    font-size: var(--text-xs);
  }
  button[aria-pressed="true"] {
    background: var(--muted);
    font-weight: 600;
  }
  button:disabled {
    opacity: 0.5;
  }
  .stage {
    margin-top: 0.5rem;
    overflow: auto;
    border: 1px solid var(--border);
    border-radius: 0.5rem;
    max-height: 65vh;
  }
  iframe {
    display: block;
    width: 100%;
    height: 24rem;
    background: white;
  }
  .image-stage {
    display: flex;
    width: 100%;
    height: 24rem;
    overflow: auto;
    scrollbar-gutter: stable both-edges;
  }
  img {
    display: block;
    flex: none;
    margin: auto;
    max-width: none;
  }
  img.unsized {
    max-width: 100%;
    max-height: 100%;
  }
  img.pixelated {
    image-rendering: pixelated;
  }
  pre {
    margin: 0;
    padding: 0.5rem;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    font-size: var(--text-xs);
  }
  .thumbnail {
    pointer-events: none;
  }
  .thumbnail iframe {
    width: calc(100% / 0.35);
    height: calc(8rem / 0.35);
  }
  .thumbnail .image-stage {
    height: 100%;
    overflow: hidden;
    scrollbar-gutter: auto;
  }
  dialog {
    width: 100%;
    height: 100%;
    max-width: none;
    max-height: none;
    padding: 1rem;
    background: var(--background);
    color: var(--foreground);
  }
  dialog[open] {
    display: flex;
    flex-direction: column;
  }
  .fullscreen-stage {
    flex: 1;
    max-height: none;
  }
  .fullscreen-stage iframe {
    height: 100%;
  }
  .fullscreen-stage .image-stage {
    height: 100%;
  }
</style>

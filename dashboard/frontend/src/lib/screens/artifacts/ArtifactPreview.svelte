<script lang="ts">
  import Code from "@lucide/svelte/icons/code";
  import Copy from "@lucide/svelte/icons/copy";
  import Eye from "@lucide/svelte/icons/eye";
  import Maximize from "@lucide/svelte/icons/maximize-2";
  import Scan from "@lucide/svelte/icons/scan";
  import X from "@lucide/svelte/icons/x";
  import ZoomIn from "@lucide/svelte/icons/zoom-in";
  import ZoomOut from "@lucide/svelte/icons/zoom-out";
  import { type Snippet, tick } from "svelte";
  import LoadingLines from "$lib/parts/loading/LoadingLines.svelte";
  import type { RefContext } from "../../../links";
  import { currentTheme, observeTheme, type Theme } from "../../../theme";
  import ArtifactMarkdown from "./ArtifactMarkdown.svelte";
  import { loadContent, message } from "./content";
  import { artifactFormat, type PreviewArtifact, previewOptions } from "./formats";

  let {
    artifact,
    thumbnail = false,
    large = false,
    linkCtx = null,
    fill = false,
    lead,
    actions,
  }: {
    artifact: PreviewArtifact;
    thumbnail?: boolean;
    large?: boolean;
    linkCtx?: RefContext | null;
    fill?: boolean;
    lead?: Snippet;
    actions?: Snippet;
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

  const contentUrl = $derived(artifact.url);
  const contentId = $derived(artifact.id);
  const contentFormat = $derived(artifact.format);

  $effect(() => {
    const [url, id, name] = [contentUrl, contentId, contentFormat];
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
    <fieldset class="group" aria-label="Artifact view">
      <button type="button" class="icon-button" aria-label="Preview" title="Preview" aria-pressed={!source} onclick={() => (source = false)}><Eye size={16} aria-hidden="true" /></button>
      <button type="button" class="icon-button" aria-label="Source" title="Source" aria-pressed={source} onclick={() => (source = true)}><Code size={16} aria-hidden="true" /></button>
    </fieldset>
  {/if}
  {#if options?.zoom && !source}
    <fieldset class="group items-center" aria-label="Zoom">
      <button type="button" class="icon-button" aria-label="Zoom out" title="Zoom out" disabled={zoom <= 0.25} onclick={() => (zoom = Math.max(0.25, zoom / 1.25))}><ZoomOut size={16} aria-hidden="true" /></button>
      <output class="min-w-12 text-center text-xs" aria-label="Zoom level">{Math.round(zoom * 100)}%</output>
      <button type="button" class="icon-button" aria-label="Zoom in" title="Zoom in" disabled={zoom >= 4} onclick={() => (zoom = Math.min(4, zoom * 1.25))}><ZoomIn size={16} aria-hidden="true" /></button>
      <button type="button" class="icon-button" aria-label="Fit" title="Fit" onclick={() => (zoom = 1)}><Scan size={16} aria-hidden="true" /></button>
    </fieldset>
  {/if}
{/snippet}

{#snippet stage()}
  {#if source && sourceText !== undefined}
    <pre>{sourceText}</pre>
  {:else if error}
    <p class="error-note m-0 p-2 text-sm" role="alert">{artifact.id}: {error}</p>
  {:else if content}
    {#if thumbnail && content.kind === "markdown"}
      <div class="page"><ArtifactMarkdown source={content.source.split("\n", large ? 60 : 24).join("\n")} linkCtx={null} /></div>
    {:else if thumbnail && content.kind === "text"}
      <pre>{content.source.split("\n", large ? 40 : 8).join("\n")}</pre>
    {:else if content.kind === "markdown"}
      <ArtifactMarkdown source={content.source} {linkCtx} />
    {:else if content.kind === "text"}
      <pre>{content.preview}</pre>
    {:else if content.kind === "html"}
      <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keep thumbnail frames out of the tab order.) -->
      <iframe {title} tabindex={thumbnail ? -1 : undefined} sandbox="allow-scripts" src={artifact.url} style:zoom={thumbnail ? undefined : zoom} style:width={thumbnail ? undefined : `${100 * Math.max(1, zoom)}%`}></iframe>
    {:else if content.kind === "image"}
      <div class="image-stage" bind:clientWidth={stageWidth} bind:clientHeight={stageHeight}>
        <img
          alt={title}
          src={current?.imageUrl}
          data-diagram={current?.theme}
          class:pixelated={pixelated}
          class:unsized={!drawn}
          style:width={drawn && `${Math.floor(drawn.width * (thumbnail ? 1 : zoom))}px`}
          style:height={drawn && `${Math.floor(drawn.height * (thumbnail ? 1 : zoom))}px`}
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
    <div class="p-2"><LoadingLines label="preview" lines={thumbnail ? 3 : 6} /></div>
  {/if}
{/snippet}

{#if thumbnail}
  <div class={["thumbnail relative overflow-hidden bg-muted", large ? "is-large" : "h-32"]} inert>
    {@render stage()}
  </div>
{:else}
  <div class={["min-w-0", fill && "flex min-h-0 flex-1 flex-col"]}>
    {#if !fullscreen}
      <div class="toolbar">
        {@render lead?.()}
        <span class="text-xs" role="status">{copyStatus}</span>
        <span class="flex-1"></span>
        {@render controls()}
        <button type="button" class="icon-button" aria-label="Copy ref" title="Copy ref" onclick={copyRef}><Copy size={16} aria-hidden="true" /></button>
        {@render actions?.()}
        <button type="button" class="icon-button" aria-label="Fullscreen" title="Fullscreen" bind:this={fullscreenButton} onclick={openFullscreen}><Maximize size={16} aria-hidden="true" /></button>
      </div>
      <div class={["stage", fill && "filled"]}>{@render stage()}</div>
    {/if}
    <dialog aria-label={`Fullscreen preview of ${title}`} bind:this={dialog} onclose={closeFullscreen}>
      {#if fullscreen}
        <div class="toolbar">
          <strong class="min-w-0 break-all text-sm">{title}</strong>
          <span class="flex-1"></span>
          {@render controls()}
          <button type="button" class="icon-button" aria-label="Close" title="Close" bind:this={closeButton} onclick={() => dialog?.close()}><X size={16} aria-hidden="true" /></button>
        </div>
        <div class="stage filled">{@render stage()}</div>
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
  .group {
    display: flex;
    gap: 0.25rem;
  }
  .stage {
    margin-top: 0.875rem;
    overflow: auto;
    border-radius: var(--surface-radius);
    background: var(--card);
    box-shadow: var(--lift);
    max-height: 75vh;
  }
  iframe {
    display: block;
    width: 100%;
    height: 70vh;
    background: white;
  }
  .image-stage {
    display: flex;
    width: 100%;
    height: 70vh;
    overflow: auto;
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
    padding: 1rem 1.25rem;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    font-size: var(--text-xs);
  }
  .stage :global(.md > :not(.md-table, pre)) {
    max-width: 90ch;
  }
  .thumbnail {
    pointer-events: none;
    mask-image: linear-gradient(black 70%, transparent);
  }
  .thumbnail .page {
    zoom: 0.55;
  }
  .thumbnail pre {
    padding: 0.75rem;
  }
  .thumbnail {
    --thumb-scale: 0.35;
    --thumb-height: 8rem;
  }
  .thumbnail.is-large {
    --thumb-scale: 0.45;
    --thumb-height: 20rem;
    height: 20rem;
    border-radius: var(--corner);
  }
  .thumbnail.is-large .page {
    zoom: 0.75;
  }
  .thumbnail iframe {
    zoom: var(--thumb-scale);
    width: 100%;
    height: calc(var(--thumb-height) / var(--thumb-scale));
  }
  .thumbnail .image-stage {
    height: 100%;
    padding: 0.5rem;
    overflow: hidden;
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
  .stage.filled {
    flex: 1;
    min-height: 0;
    max-height: none;
  }
  .stage.filled {
    display: flex;
    flex-direction: column;
  }
  .stage.filled iframe,
  .stage.filled .image-stage {
    flex: 1 1 0;
    min-height: 0;
  }
</style>

<script lang="ts">
  import type { ReviewMedia } from "../../../api-types";
  import {
    currentChapter,
    mediaUrl,
    playableChapters,
    skipTarget,
  } from "./reviewModel";

  let { media, effort, phase }: { media: ReviewMedia; effort: string; phase: string } = $props();

  let video: HTMLVideoElement | undefined = $state();
  let active = $state(0);
  let playError = $state("");

  const chapters = $derived(playableChapters(media));
  const src = $derived(media.video ? mediaUrl(effort, phase, media.revision, media.video) : "");
  const calm = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

  function onTime(): void {
    if (!video) return;
    const target = skipTarget(video.currentTime, chapters);
    if (target === "end") video.pause();
    else if (target !== null) video.currentTime = target;
    active = Math.max(0, currentChapter(video.currentTime, chapters));
  }

  function play(start: number): void {
    if (!video) return;
    video.currentTime = start + 0.05;
    playError = "";
    video.play().catch((cause: unknown) => {
      if (cause instanceof DOMException && cause.name === "AbortError") return;
      playError = `The video cannot play: ${cause instanceof Error ? cause.message : String(cause)}`;
    });
  }
</script>

<section class="walk" data-review-walkthrough>
  <h2>Walkthrough</h2>
  <video
    bind:this={video}
    {src}
    controls
    muted
    playsinline
    preload={calm ? "metadata" : "auto"}
    aria-label="Walkthrough of the changed screens"
    ontimeupdate={onTime}
  ></video>
  {#if playError}
    <p class="error-note" role="alert">{playError}</p>
  {/if}
  {#if chapters.length}
    <fieldset class="chap">
      <legend class="sr-only">Chapters</legend>
      {#each chapters as chapter, index (chapter.screen)}
        <button
          type="button"
          data-chapter={chapter.screen}
          aria-current={index === active ? "true" : undefined}
          onclick={() => play(chapter.start)}
        >{chapter.label}</button>
      {/each}
    </fieldset>
  {/if}
</section>

<style>
  .walk {
    display: grid;
    gap: 10px;
  }

  h2 {
    margin: 0;
    font-size: var(--text-base);
    font-weight: 680;
  }

  video {
    display: block;
    width: 100%;
    aspect-ratio: 8 / 5;
    border-radius: var(--surface-radius);
    background: var(--muted);
    box-shadow:
      0 0 0 1px var(--border),
      var(--lift);
  }

  .chap {
    display: flex;
    min-width: 0;
    margin: 0;
    padding: 0;
    border: 0;
    flex-wrap: wrap;
    gap: 4px;
  }

  .chap button {
    min-height: 32px;
    padding: 0 12px;
    border: 0;
    border-radius: var(--corner);
    background: none;
    color: var(--text-muted);
    font: inherit;
    font-size: var(--text-sm);
    cursor: pointer;
  }

  .chap button:hover {
    color: var(--ink);
  }

  .chap button:focus-visible {
    outline: 2px solid var(--ring);
    outline-offset: 3px;
  }

  .chap button[aria-current="true"] {
    background: color-mix(in oklab, var(--foreground) 6%, transparent);
    color: var(--ink);
    font-weight: 600;
  }
</style>

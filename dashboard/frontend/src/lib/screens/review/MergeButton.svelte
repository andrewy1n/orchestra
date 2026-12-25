<script lang="ts">
  import GitMerge from "@lucide/svelte/icons/git-merge";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import X from "@lucide/svelte/icons/x";
  import type { MergeControl } from "./reviewModel";

  let {
    control,
    busy = false,
    onact,
  }: { control: MergeControl; busy?: boolean; onact: (control: MergeControl) => void } = $props();
</script>

<button
  type="button"
  class="merge-button"
  data-merge-control={control.kind}
  title={control.title}
  aria-pressed={control.kind === "merge" ? undefined : control.kind === "on"}
  aria-busy={busy}
  disabled={busy}
  onclick={() => onact(control)}
>
  {#if control.kind === "on"}
    <span class="spin"><LoaderCircle size={16} aria-hidden="true" /></span>
  {:else}
    <GitMerge size={16} aria-hidden="true" />
  {/if}
  {control.label}
  {#if control.kind === "on"}<X size={12} aria-hidden="true" />{/if}
</button>

<style>
  .merge-button {
    display: inline-flex;
    flex: none;
    align-items: center;
    gap: 7px;
    min-height: 36px;
    padding: 0 14px;
    border: 0;
    border-radius: var(--corner);
    background: color-mix(in oklab, var(--stage-done) 18%, transparent);
    color: var(--stage-done-text);
    font: inherit;
    font-size: var(--text-sm);
    font-weight: 620;
    cursor: pointer;
    transition: background 0.15s;
  }

  .merge-button:hover:not(:disabled) {
    background: color-mix(in oklab, var(--stage-done) 30%, transparent);
  }

  .merge-button[data-merge-control="enable"] {
    background: color-mix(in oklab, var(--foreground) 6%, transparent);
    color: var(--ink);
  }

  .merge-button[data-merge-control="enable"]:hover:not(:disabled) {
    background: color-mix(in oklab, var(--foreground) 12%, transparent);
  }

  .merge-button:focus-visible {
    outline: 2px solid var(--ring);
    outline-offset: 3px;
  }

  .merge-button:disabled {
    cursor: progress;
    opacity: 0.6;
  }

  .spin {
    display: inline-flex;
    animation: spin 1.6s linear infinite;
  }

  @keyframes spin {
    to {
      transform: rotate(1turn);
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .spin {
      animation: none;
    }

    .merge-button {
      transition: none;
    }
  }

  @media (max-width: 620px) {
    .merge-button {
      width: 100%;
      justify-content: center;
    }
  }
</style>

<script lang="ts">
  import * as Dialog from "$lib/components/ui/dialog";
  import type { StoryMark } from "../../../api-types";

  let { mark = $bindable() }: { mark: StoryMark | null } = $props();
</script>

<Dialog.Root open={!!mark} onOpenChange={(open) => { if (!open) mark = null; }}>
  {#if mark}
    <Dialog.Content class="flex max-h-[calc(100dvh-3rem)] flex-col gap-4 overflow-hidden sm:max-w-6xl" aria-describedby={undefined} data-mark-dialog>
      <Dialog.Title class="pr-10 text-base font-semibold wrap-anywhere">{mark.text}</Dialog.Title>
      <pre>{mark.detail}</pre>
    </Dialog.Content>
  {/if}
</Dialog.Root>

<style>
  pre { min-height: 0; margin: 0; overflow: auto; padding: 12px 14px; border-radius: var(--corner); background: var(--background); color: var(--text-muted); font-family: var(--mono); font-size: var(--text-xs); line-height: 1.5; white-space: pre-wrap; overflow-wrap: anywhere; }
</style>

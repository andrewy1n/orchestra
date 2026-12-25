<script lang="ts">
  import { Button } from "$lib/components/ui/button/index.js";
  import * as Dialog from "$lib/components/ui/dialog/index.js";
  import Label from "$lib/parts/Label.svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import Status from "$lib/parts/Status.svelte";
  import { inspector } from "$lib/state/inspector.svelte";
  import { overlay } from "$lib/state/overlay.svelte";
  import { leaveHref } from "$lib/state/polling.svelte";
  import { md } from "$lib/state/refs";
  import { closeDetail } from "../../detail";
  import { renderInlineMarkdown } from "../../markdown";
  import LinkedArtifacts from "./artifacts/LinkedArtifacts.svelte";
  import NodeInspector from "./phase/NodeInspector.svelte";

  const target = $derived(overlay.target);
  const view = $derived(overlay.overlayView);
</script>

<Dialog.Root
  open={Boolean(target)}
  onOpenChange={(open) => {
    if (!open) closeDetail(leaveHref());
  }}
>
  {#if target}
    <Dialog.Content
      showCloseButton={false}
      class="detail-panel flex flex-col sm:max-w-3xl"
      data-detail={target.kind}
      aria-describedby={undefined}
      inert={overlay.pendingWrite ? true : undefined}
      onOpenAutoFocus={(event) => event.preventDefault()}
      onCloseAutoFocus={(event) => event.preventDefault()}
    >
      <header class="detail-head">
        <div class="min-w-0">
          <Dialog.Title class="detail-title" id="overlay-who">
            {@html renderInlineMarkdown(view?.who ?? target.kind)}
          </Dialog.Title>
          {#if view?.ctx}<p class="detail-context">{view.ctx}</p>{/if}
        </div>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          data-act="close-detail"
          onclick={() => closeDetail(leaveHref())}
        >
          Back
        </Button>
      </header>
      <div class="detail-body min-h-0 flex-1 overflow-y-auto">
        {#if overlay.detailLoading}
          <p class="empty-note">Loading…</p>
        {:else if overlay.detailError}
          <p class="error-note">{overlay.detailError}</p>
        {:else if overlay.detailPayload && view}
          {#if view.chips.length}
            <div class="chips" data-detail-chips>
              {#each view.chips as chip, index (index)}
                {#if chip.href}
                  <Label href={chip.href} data-chip-link>{chip.label}</Label>
                {:else if chip.tone !== undefined}
                  <Status tone={chip.tone}>{chip.label}</Status>
                {:else}
                  <Label>{chip.label}</Label>
                {/if}
              {/each}
            </div>
          {/if}
          {#if overlay.writeError && !overlay.pendingWrite}
            <p class="write-error" data-write-error>{overlay.writeError}</p>
          {/if}
          {#each view.sections as section, index (section.title + index)}
            <section class="grid gap-2">
              {#if section.title}<SectionHeading title={section.title} />{/if}
              <div
                class="md"
                data-detail-section={section.title || "body"}
              >{@html md(section.body, overlay.linkCtx)}</div>
            </section>
          {/each}
          {#if target.kind === "backlog"}
            <LinkedArtifacts kind="idea" name={view.subject} />
          {/if}
          {#if overlay.overlayChoices.length}
            <div class="overlay-actions" data-write-actions>
              {#each overlay.overlayChoices as choice (choice.action)}
                <Button
                  type="button"
                  variant="outline"
                  data-write-action={choice.action}
                  onclick={() => overlay.openConfirm(choice)}
                >
                  {choice.label}
                </Button>
              {/each}
            </div>
          {/if}
          <!-- Probe text for acceptances; not shown as a JSON dump. -->
          <pre data-detail-payload class="sr-only">{view.probe}</pre>
        {/if}
      </div>
    </Dialog.Content>
  {/if}
</Dialog.Root>

<Dialog.Root open={inspector.expanded && inspector.open} onOpenChange={(open) => { if (!open) inspector.collapse(); }}>
  {#if inspector.expanded && inspector.open}
    <Dialog.Content
      showCloseButton={false}
      class="detail-panel flex flex-col h-[calc(100dvh-2rem)] sm:max-w-5xl"
      data-detail="node-inspector"
      aria-labelledby="dialog-title"
      aria-describedby={undefined}
      onOpenAutoFocus={(event) => {
        event.preventDefault();
        (
          document.getElementById(`dialog-tab-${inspector.tab}`) ??
          document.getElementById("dialog-title")
        )?.focus();
      }}
      onCloseAutoFocus={(event) => event.preventDefault()}
    >
      <div class="detail-body min-h-0 flex-1 overflow-y-auto">
        <NodeInspector placement="dialog" wide onclose={() => inspector.collapse()} />
      </div>
    </Dialog.Content>
  {/if}
</Dialog.Root>

<style>
  :global(.detail-panel[data-slot="dialog-content"]) {
    gap: 0;
    max-height: calc(100dvh - 2rem);
    padding: 0;
    overflow: hidden;
    border: 0;
    border-radius: var(--surface-radius);
    background: var(--card);
  }

  .detail-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 16px;
    padding: 22px 24px 0;
  }

  :global(.detail-title) {
    font-size: var(--text-base);
    font-weight: 670;
    line-height: 1.3;
    overflow-wrap: anywhere;
  }

  .detail-context {
    margin: 6px 0 0;
    color: var(--text-muted);
    font-size: var(--text-xs);
    overflow-wrap: anywhere;
  }

  .detail-body {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    align-content: start;
    gap: 20px;
    padding: 16px 24px 24px;
  }

  .detail-body :global(.md > :last-child) {
    margin: 0;
  }

  .overlay-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }

  .chips {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 8px;
  }

  .write-error {
    color: var(--fail);
    margin: 0 0 12px;
    font-size: var(--text-xs);
  }
</style>

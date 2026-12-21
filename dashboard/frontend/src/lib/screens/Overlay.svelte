<script lang="ts">
  import { Badge } from "$lib/components/ui/badge/index.js";
  import { Button } from "$lib/components/ui/button/index.js";
  import * as Dialog from "$lib/components/ui/dialog/index.js";
  import { inspector } from "$lib/state/inspector.svelte";
  import { overlay } from "$lib/state/overlay.svelte";
  import { leaveHref } from "$lib/state/polling.svelte";
  import { md } from "$lib/state/refs";
  import { closeDetail } from "../../detail";
  import LinkedArtifacts from "./artifacts/LinkedArtifacts.svelte";
  import { chipVariant } from "./chipVariant";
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
      class="flex h-[calc(100dvh-2rem)] flex-col gap-0 overflow-hidden p-0 sm:max-w-5xl"
      data-detail={target.kind}
      aria-describedby={undefined}
      inert={overlay.pendingWrite ? true : undefined}
      onOpenAutoFocus={(event) => event.preventDefault()}
      onCloseAutoFocus={(event) => event.preventDefault()}
    >
      <header class="flex items-center gap-3 border-b px-4 py-3">
        <Button
          type="button"
          variant="outline"
          size="sm"
          data-act="close-detail"
          onclick={() => closeDetail(leaveHref())}
        >
          Back
        </Button>
        <div class="flex min-w-0 flex-col">
          <Dialog.Title class="truncate text-base font-semibold" id="overlay-who">
            {view?.who ?? target.kind}
          </Dialog.Title>
          {#if view?.ctx}
            <span class="truncate text-xs text-muted-foreground">{view.ctx}</span>
          {/if}
        </div>
      </header>
      <div class="min-h-0 flex-1 overflow-y-auto px-4 py-3">
        {#if overlay.detailLoading}
          <p class="empty-note">Loading…</p>
        {:else if overlay.detailError}
          <p class="error-note">{overlay.detailError}</p>
        {:else if overlay.detailPayload && view}
          {#if view.chips.length}
            <div class="chips" data-detail-chips>
              {#each view.chips as chip, index (index)}
                {#if chip.href}
                  <a href={chip.href} data-chip-link><Badge variant={chipVariant(chip.tone)}>{chip.label}</Badge></a>
                {:else}
                  <Badge variant={chipVariant(chip.tone)}>{chip.label}</Badge>
                {/if}
              {/each}
            </div>
          {/if}
          {#if overlay.writeError && !overlay.pendingWrite}
            <p class="write-error" data-write-error>{overlay.writeError}</p>
          {/if}
          {#each view.sections as section, index (section.title + index)}
            <section class="mb-4 flex flex-col gap-2 text-sm">
              {#if section.title}
                <div class="font-semibold text-foreground" data-section-card>{section.title}</div>
              {/if}
              <div
                class="md rounded-md border bg-card px-3 py-2.5"
                data-detail-section={section.title || "body"}
              >{@html md(section.body, overlay.linkCtx)}</div>
            </section>
          {/each}
          {#if target.kind === "backlog"}
            <div class="mb-4"><LinkedArtifacts kind="idea" name={view.who} /></div>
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
      <footer class="border-t px-4 py-2 text-xs text-muted-foreground">
        <span><b>Esc</b> back</span>
      </footer>
    </Dialog.Content>
  {/if}
</Dialog.Root>

<Dialog.Root open={inspector.expanded && inspector.open} onOpenChange={(open) => { if (!open) inspector.collapse(); }}>
  {#if inspector.expanded && inspector.open}
    <Dialog.Content
      showCloseButton={false}
      class="flex h-[calc(100dvh-2rem)] flex-col gap-0 overflow-hidden p-0 sm:max-w-5xl"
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
      <div class="min-h-0 flex-1 overflow-y-auto px-4 py-3">
        <NodeInspector placement="dialog" wide onclose={() => inspector.collapse()} />
      </div>
      <footer class="border-t px-4 py-2 text-xs text-muted-foreground">
        <span><b>Esc</b> back</span>
      </footer>
    </Dialog.Content>
  {/if}
</Dialog.Root>

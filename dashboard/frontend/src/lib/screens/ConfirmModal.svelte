<script lang="ts">
  import { Button } from "$lib/components/ui/button/index.js";
  import * as Dialog from "$lib/components/ui/dialog/index.js";
  import { Input } from "$lib/components/ui/input/index.js";
  import { overlay } from "$lib/state/overlay.svelte";
  import { DISMISS_REASONS, isIdeaDismiss, needsReplacement } from "../../actions";
</script>

<Dialog.Root
  open={Boolean(overlay.pendingWrite)}
  onOpenChange={(open) => {
    if (!open) overlay.cancelConfirm();
  }}
>
  {#if overlay.pendingWrite}
    <Dialog.Content
      showCloseButton={false}
      data-confirm
      onOpenAutoFocus={(event) => event.preventDefault()}
      onCloseAutoFocus={(event) => event.preventDefault()}
    >
      <Dialog.Header>
        <Dialog.Title>{overlay.pendingWrite.label}?</Dialog.Title>
        <Dialog.Description>This records your decision on this item. Esc cancels.</Dialog.Description>
      </Dialog.Header>
      {#if isIdeaDismiss(overlay.pendingWrite)}
        <div class="grid gap-2" data-dismiss-reason>
          <label class="text-sm font-medium" for="confirm-reason">Reason</label>
          <select id="confirm-reason" data-confirm-reason bind:value={overlay.confirmReason}>
            <option value="">Pick a reason</option>
            {#each DISMISS_REASONS as reason (reason)}<option value={reason}>{reason}</option>{/each}
          </select>
          {#if needsReplacement(overlay.confirmReason)}
            <label class="text-sm font-medium" for="confirm-replaced-by">Replaced by</label>
            <Input
              id="confirm-replaced-by"
              type="text"
              data-confirm-replaced-by
              placeholder="Subject of the replacing idea"
              bind:value={overlay.confirmReplacedBy}
            />
          {/if}
        </div>
      {/if}
      {#if overlay.confirmLocalError}
        <p class="text-sm text-destructive" data-confirm-local-error>{overlay.confirmLocalError}</p>
      {/if}
      {#if overlay.writeError}
        <p class="text-sm text-destructive" data-write-error>{overlay.writeError}</p>
      {/if}
      <Dialog.Footer>
        <Button type="button" variant="outline" data-confirm-cancel onclick={overlay.cancelConfirm}>
          Cancel
        </Button>
        <Button
          type="button"
          data-confirm-submit
          disabled={overlay.writeBusy}
          onclick={() => void overlay.submitConfirm()}
        >
          {overlay.pendingWrite.label}
        </Button>
      </Dialog.Footer>
    </Dialog.Content>
  {/if}
</Dialog.Root>

<style>
  [data-confirm-reason] {
    min-height: 36px;
    padding: 6px 10px;
    border: 1px solid var(--input);
    border-radius: var(--corner);
    background: var(--panel);
    color: var(--ink);
    font-size: var(--text-sm);
  }
</style>

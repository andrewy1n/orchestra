<script lang="ts">
  import X from "@lucide/svelte/icons/x";
  import { Button } from "$lib/components/ui/button/index.js";
  import * as Dialog from "$lib/components/ui/dialog/index.js";
  import { Input } from "$lib/components/ui/input/index.js";
  import { postJson } from "../../api";

  let {
    subject,
    reasons,
    replacementReasons,
    ondone,
  }: {
    subject: string;
    reasons: string[];
    replacementReasons: string[];
    ondone: () => void;
  } = $props();

  let open = $state(false);
  let reason = $state("");
  let replacedBy = $state("");
  let error = $state("");
  let busy = $state(false);
  const needsReplacement = $derived(replacementReasons.includes(reason));

  async function submit(): Promise<void> {
    if (!reason) {
      error = "Pick a reason for dismissing this idea";
      return;
    }
    if (needsReplacement && !replacedBy.trim()) {
      error = "Name the idea that replaces this one";
      return;
    }
    busy = true;
    error = "";
    try {
      await postJson(`ideas/${encodeURIComponent(subject)}/dismiss`, {
        reason,
        ...(needsReplacement ? { replaced_by: replacedBy.trim() } : {}),
      });
      open = false;
      ondone();
    } catch (cause) {
      error = cause instanceof Error ? cause.message : String(cause);
    } finally {
      busy = false;
    }
  }
</script>

<Dialog.Root
  bind:open
  onOpenChange={(next) => {
    if (next) {
      reason = "";
      replacedBy = "";
      error = "";
    }
  }}
>
  <Dialog.Trigger>
    {#snippet child({ props })}
      <Button {...props} type="button" variant="ghost" size="sm" class="-ml-2 justify-start pointer-coarse:min-h-11" data-dismiss-idea>
        <X size={14} aria-hidden="true" />
        Dismiss
      </Button>
    {/snippet}
  </Dialog.Trigger>
  <Dialog.Content showCloseButton={false} data-confirm>
    <Dialog.Header>
      <Dialog.Title>Dismiss this idea?</Dialog.Title>
      <Dialog.Description>This records your decision on this idea. Esc cancels.</Dialog.Description>
    </Dialog.Header>
    <div class="grid gap-2" data-dismiss-reason>
      <label class="text-sm font-medium" for="dismiss-reason">Reason</label>
      <select id="dismiss-reason" class="control" data-confirm-reason bind:value={reason}>
        <option value="">Pick a reason</option>
        {#each reasons as option (option)}<option value={option}>{option}</option>{/each}
      </select>
      {#if needsReplacement}
        <label class="text-sm font-medium" for="dismiss-replaced-by">Replaced by</label>
        <Input
          id="dismiss-replaced-by"
          type="text"
          data-confirm-replaced-by
          placeholder="Subject of the replacing idea"
          bind:value={replacedBy}
        />
      {/if}
    </div>
    {#if error}<p class="text-sm text-destructive" role="alert" data-write-error>{error}</p>{/if}
    <Dialog.Footer>
      <Button type="button" variant="outline" data-confirm-cancel onclick={() => (open = false)}>Cancel</Button>
      <Button type="button" data-confirm-submit disabled={busy} onclick={() => void submit()}>Dismiss</Button>
    </Dialog.Footer>
  </Dialog.Content>
</Dialog.Root>

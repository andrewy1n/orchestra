<script lang="ts">
  import Peek from "$lib/parts/Peek.svelte";
  import type { NeedsYouItem } from "../../api-types";
  import { firstSentence } from "../../hubText";
  import { NEED_KIND_LABELS, needTitle } from "../../needKinds";
  import CopyPrompt from "./CopyPrompt.svelte";
  import { plainReasons, type Reason } from "./work/blockers";

  let { item, titles, showEffort = true }: {
    item: NeedsYouItem;
    titles: ReadonlyMap<string, string>;
    showEffort?: boolean;
  } = $props();

  let tile = $state<HTMLElement | null>(null);
  let open = $state(false);
  let openedByTile = false;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const side = $derived(open && tile && tile.getBoundingClientRect().left >= 376 ? "left" : "bottom");
  const draft = $derived(item.kind === "draft-pr-blockers");
  const details = $derived(item.details ?? []);
  const checksPassed = $derived(draft && item.details != null && details.length === 0);
  const stopped = $derived(item.kind === "run-stopped");
  const alert = $derived(stopped || (draft && !checksPassed));
  const pullRequest = $derived(/^Unblock draft PR (#\d+): /.exec(item.title)?.[1]);
  const title = $derived(needTitle(item.title));
  const heading = $derived(
    stopped ? "Why it stopped" : alert ? "What blocks it" : "Details",
  );
  const reasons = $derived.by((): Reason[] => {
    if (details.length) return plainReasons(details, titles);
    return [{ text: firstSentence(item.text.replaceAll("`", ""), 140), items: [] }];
  });

  function hover(next: boolean, event: PointerEvent): void {
    if (event.pointerType === "touch") return;
    clearTimeout(timer);
    if (!next && !openedByTile) return;
    timer = setTimeout(() => {
      openedByTile = next;
      open = next;
    }, next ? 200 : 120);
  }

  function keepOpen(event: MouseEvent): void {
    if (!open || !openedByTile) return;
    openedByTile = false;
    event.stopPropagation();
  }

  $effect(() => () => clearTimeout(timer));
</script>

<article
  class="surface need-tile"
  class:alert
  data-needs={item.id}
  bind:this={tile}
  onpointerenter={(event) => hover(true, event)}
  onpointerleave={(event) => hover(false, event)}
>
  <span class="need-kind" data-need-kind={item.kind}>{NEED_KIND_LABELS[item.kind]}</span>
  <a class="need-title" href={item.href}>{title}</a>
  <div class="need-where">
    {#if showEffort && item.effort}<span data-need-effort>{item.effort}</span>{/if}
    {#if pullRequest}<span>PR {pullRequest}</span>{/if}
    {#if alert && !stopped}
      <span>
        {details.length === 0
          ? "Review the draft’s gate checks."
          : details.length === 1
            ? "One gate check needs attention."
            : `${details.length} gate checks need attention.`}
      </span>
    {/if}
  </div>
  {#if stopped}<p class="need-why" data-need-why>{item.text.replaceAll("`", "")}</p>{/if}
  <footer>
    <span class="need-peek" onclickcapture={keepOpen}>
      <Peek
        bind:open
        {side}
        anchor={tile}
        onpointerenter={(event) => hover(true, event)}
        onpointerleave={(event) => hover(false, event)}
      >
        {#snippet trigger(props)}
          <button {...props} type="button" class="peek-hint">{heading}</button>
        {/snippet}
        <strong>{heading}</strong>
        <ul class="peek-list">
          {#each reasons as reason, index (index)}
            <li>
              {reason.text}
              {#if reason.items.length}
                <ul>
                  {#each reason.items as name, at (at)}<li>{name}</li>{/each}
                </ul>
              {/if}
            </li>
          {/each}
        </ul>
        <span class="peek-label">The prompt you copy</span>
        <code>{item.prompt}</code>
      </Peek>
    </span>
    <CopyPrompt prompt={item.prompt} />
  </footer>
</article>

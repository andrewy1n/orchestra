<script lang="ts">
  import RoundDetail from "./RoundDetail.svelte";
  import StabilizeMatrix from "./StabilizeMatrix.svelte";
  import { isStacked, type StabilizeModel } from "./stabilizeModel";

  let {
    model,
    onselect,
  }: { model: StabilizeModel; onselect: (id: string) => void } = $props();

  let picked: number | null = $state(null);
  let root: HTMLDivElement | undefined = $state();
  let width = $state(0);

  const latest = $derived(model.rounds.at(-1));
  const current = $derived(
    model.rounds.find((round) => round.round === picked) ?? latest,
  );
  const stacked = $derived(isStacked(width, model.rounds.length));

  $effect(() => {
    const el = root;
    if (!el) return;
    const measure = () => {
      width = el.clientWidth;
    };
    measure();
    if (typeof ResizeObserver !== "function") return;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  });
</script>

<div bind:this={root} data-stabilize-view>
  {#if !current}
    <div class="stabilize-panel" data-stabilize-initial>
      <p class="build-node-meta mb-2 mt-0">No repair rounds yet. Phase verification results:</p>
      {#if model.initial.length}
        <ul class="m-0 list-none p-0">
          {#each model.initial as check (check.name)}
            <li class="flex justify-between gap-3 border-t border-border py-1.5 first:border-t-0" data-initial-check={check.name}>
              <span>{check.name}</span>
              <span class="build-status-text" data-build-tone={check.result === "pass" ? "ok" : "bad"}>{check.result}</span>
            </li>
          {/each}
        </ul>
      {:else}
        <p class="build-node-meta m-0">No check results recorded.</p>
      {/if}
    </div>
  {:else}
    <div class="stabilize-view" data-layout={stacked ? "stacked" : "split"}>
      <StabilizeMatrix
        {model}
        selected={current.round}
        onround={(round) => (picked = round)}
        oncheck={(round, check) => onselect(`stabilize:check:${round}:${check}`)}
      />
      <RoundDetail
        round={current}
        oncheck={(round, check) => onselect(`stabilize:check:${round}:${check}`)}
        onlane={onselect}
      />
    </div>
  {/if}
</div>

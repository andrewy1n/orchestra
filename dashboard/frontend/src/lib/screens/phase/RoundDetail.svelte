<script lang="ts">
  import { nodeTone } from "./buildStatus";
  import { sentenceCase } from "./nodeLabels";
  import { checkId, NOT_RECORDED, type RoundView } from "./stabilizeModel";

  let {
    round,
    oncheck,
    onlane,
  }: {
    round: RoundView;
    oncheck: (round: number, check: string) => void;
    onlane: (id: string) => void;
  } = $props();

  const failing = (count: number | null) =>
    count === null ? NOT_RECORDED : `${count} failing`;
</script>

<div class="stabilize-panel" data-round-detail={round.round}>
  <div class="mb-3 flex items-center gap-2.5">
    <b class="text-sm">Round {round.round}</b>
    <span
      class="build-status-text"
      data-build-tone={nodeTone(round.running ? "running" : round.outcome)}
      data-round-outcome-text
    >{round.running ? "Running" : sentenceCase(round.outcome)}</span>
  </div>
  <dl class="stabilize-facts">
    <div><dt>Started with</dt><dd data-fact="start">{failing(round.startFailing)}</dd></div>
    <div><dt>Ended with</dt><dd data-fact="end">{round.running ? "Verifying" : failing(round.endFailing)}</dd></div>
    <div><dt>Duration</dt><dd data-fact="duration">{round.duration}</dd></div>
    <div><dt>Cost</dt><dd data-fact="cost">{round.cost}</dd></div>
    <div>
      <dt>Revision</dt>
      <dd class="font-mono" data-fact="revision">{round.base || "?"} → {round.result || "pending"}</dd>
    </div>
  </dl>
  {#if round.note}
    <p class="build-node-deviation mb-3" data-round-note>{round.note}</p>
  {/if}
  <div class="stabilize-groups">
    {#each round.groups as group (group.state)}
      <div data-check-group={group.state}>
        <h3 class="mb-2 mt-0 text-xs font-semibold text-muted-foreground">{group.label}</h3>
        <div class="stabilize-chips">
          {#each group.checks as check (check)}
            <button
              type="button"
              class="stabilize-chip"
              data-state={group.state}
              data-inspector-target={checkId(round.round, check)}
              onclick={() => oncheck(round.round, check)}
            >{check}</button>
          {/each}
        </div>
      </div>
    {/each}
  </div>
  <h3 class="mb-2 mt-0 text-xs font-semibold text-muted-foreground">Lanes</h3>
  {#if round.lanes.length}
    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <!-- biome-ignore lint/a11y/noNoninteractiveTabindex: a scrollable table must be keyboard reachable -->
    <section class="stabilize-lanes-scroll" aria-label="Lanes" tabindex="0" data-round-lanes-scroll>
    <table class="stabilize-lanes" data-round-lanes>
      <thead>
        <tr><th>Lane</th><th>Model</th><th>Status</th><th class="num">Duration</th><th class="num">Cost</th></tr>
      </thead>
      <tbody>
        {#each round.lanes as lane (lane.id)}
          <tr class="stabilize-lane-row" data-lane={lane.id}>
            <td>
              <button type="button" class="border-0 bg-transparent p-0 font-semibold text-inherit" data-inspector-target={lane.id} onclick={() => onlane(lane.id)}>{lane.name}</button>
            </td>
            <td>{lane.model}</td>
            <td><span class="build-status-text" data-build-tone={nodeTone(lane.status)}>{sentenceCase(lane.status)}</span></td>
            <td class="num">{lane.duration}</td>
            <td class="num">{lane.cost}</td>
          </tr>
        {/each}
      </tbody>
    </table>
    </section>
  {:else}
    <p class="build-node-meta m-0">No lanes recorded for this round.</p>
  {/if}
</div>

<script lang="ts">
  import { nodeTone } from "./buildStatus";
  import {
    CELL_LABEL,
    type CellState,
    checkId,
    type StabilizeModel,
  } from "./stabilizeModel";

  let {
    model,
    selected,
    onround,
    oncheck,
  }: {
    model: StabilizeModel;
    selected: number;
    onround: (round: number) => void;
    oncheck: (round: number, check: string) => void;
  } = $props();

  const legend: CellState[] = ["failing", "fixed", "broke", "repairing", "passing"];
</script>

<div class="stabilize-panel stabilize-matrix" data-stabilize-matrix>
  <table>
    <thead>
      <tr>
        <th scope="col" class="text-left font-medium text-muted-foreground">Round</th>
        {#each model.rounds as round (round.round)}
          <th scope="col" data-selected={round.round === selected} data-round-column={round.round}>
            <button
              type="button"
              class="stabilize-round-head"
              aria-pressed={round.round === selected}
              aria-label="Round {round.round}, {round.outcome}"
              data-build-tone={nodeTone(round.running ? "running" : round.outcome)}
              onclick={() => onround(round.round)}
            >
              {round.round}
              <i class="stabilize-round-bar" data-round-outcome={round.outcome}></i>
            </button>
          </th>
        {/each}
      </tr>
    </thead>
    <tbody>
      {#each model.rows as row (row.check)}
        <tr data-check-row={row.check}>
          <th scope="row">{row.check}</th>
          {#each row.cells as cell (cell.round)}
            <td data-selected={cell.round === selected}>
              <button
                type="button"
                class="stabilize-cell"
                data-state={cell.state}
                data-cell={`${cell.round}:${row.check}`}
                data-inspector-target={checkId(cell.round, row.check)}
                aria-label="{row.check}, round {cell.round}: {CELL_LABEL[cell.state]}"
                title="{row.check}, round {cell.round}: {CELL_LABEL[cell.state]}"
                onclick={() => oncheck(cell.round, row.check)}
              ></button>
            </td>
          {/each}
        </tr>
      {/each}
    </tbody>
  </table>
  <div class="stabilize-legend">
    {#each legend as state (state)}
      <span><i class="stabilize-cell" data-state={state}></i>{CELL_LABEL[state]}</span>
    {/each}
  </div>
</div>

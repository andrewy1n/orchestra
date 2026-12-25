<script lang="ts">
  import { barText, plural, type RunEntry, type RunTone, runFigure } from "./runsModel";

  let {
    entries,
    counts,
    onopen,
  }: {
    entries: RunEntry[];
    counts: Record<RunTone, number>;
    onopen: (id: string) => void;
  } = $props();

  const HINT = "Each bar is one run. The height is its length. Select a bar to open the run.";
  const KEYS: { tone: RunTone; label: string }[] = [
    { tone: "running", label: "running" },
    { tone: "finished", label: "finished" },
    { tone: "stopped", label: "stopped on a problem" },
    { tone: "cancelled", label: "cancelled" },
  ];

  let bars = $state<HTMLElement>();
  let pointed = $state("");
  let current = $state("");

  const figure = $derived(runFigure(entries));
  const shown = $derived(entries.find(({ id }) => id === pointed));
  const order = $derived(figure.days.flatMap((day) => day.bars.map(({ entry }) => entry.id)));
  const stop = $derived(order.includes(current) ? current : order.at(-1));

  function move(event: KeyboardEvent, id: string): void {
    const at = order.indexOf(id);
    const next = { ArrowLeft: at - 1, ArrowRight: at + 1, Home: 0, End: order.length - 1 }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    const target = order[Math.min(Math.max(next, 0), order.length - 1)];
    [...(bars?.querySelectorAll<HTMLElement>("[data-bar]") ?? [])]
      .find((bar) => bar.dataset.bar === target)
      ?.focus();
  }
</script>

<section class="figure" aria-label="Runs of the last 7 days" data-runs-figure>
  <h2>{plural(entries.length, "run")} in the last 7 days</h2>
  <div class="key">
    {#each KEYS as { tone, label } (tone)}
      {#if counts[tone] || tone === "finished"}
        <span data-key={tone}><i class={tone} class:down={tone === "stopped" || tone === "cancelled"} aria-hidden="true"></i>{counts[tone]} {label}</span>
      {/if}
    {/each}
  </div>
  <div class="plot">
    <div class="axis" aria-hidden="true">
      {#each figure.ticks as mark (mark.top)}
        <div class="mark" style:top="{mark.top}px"><span>{mark.label}</span></div>
      {/each}
      <div class="mark zero" style:top="{figure.baseline}px"><span>Finished</span><span>Stopped</span></div>
    </div>
    <div class="days" bind:this={bars}>
      {#each figure.days as day (day.key)}
        <div class="day" style:flex-grow={day.bars.length} style:--bars={day.bars.length}>
          <div class="bars" style:height="{figure.height}px">
            {#each day.bars as bar (bar.entry.id)}
              <button
                type="button"
                class={["bar", bar.entry.tone, bar.up && "up"]}
                data-bar={bar.entry.id}
                aria-label={bar.text}
                tabindex={bar.entry.id === stop ? 0 : -1}
                onclick={() => onopen(bar.entry.id)}
                onkeydown={(event) => move(event, bar.entry.id)}
                onfocus={() => (pointed = current = bar.entry.id)}
                onblur={() => (pointed = "")}
                onpointerenter={() => (pointed = bar.entry.id)}
                onpointerleave={() => (pointed = "")}
              >
                <i style:top="{bar.top}px" style:height="{bar.length}px"></i>
              </button>
            {/each}
          </div>
          <p><b>{day.label}</b> {day.finished} of {day.bars.length} finished</p>
        </div>
      {/each}
    </div>
  </div>
  <p class="readout" data-runs-readout>{shown ? barText(shown) : HINT}</p>
</section>

<style>
  .figure {
    margin: 18px 0 30px;
  }

  h2 {
    font-size: var(--text-base);
    font-weight: 650;
  }

  .key {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 18px;
    margin-top: 6px;
    color: var(--text-muted);
    font-size: var(--text-sm);
  }

  .key span {
    display: inline-flex;
    align-items: center;
    gap: 7px;
  }

  .key i {
    width: 6px;
    height: 14px;
    border-radius: var(--corner-small) var(--corner-small) 0 0;
    background: var(--b);
  }

  .key .down {
    border-radius: 0 0 var(--corner-small) var(--corner-small);
  }

  .finished {
    --b: var(--stage-done);
  }

  .stopped {
    --b: color-mix(in oklab, var(--fail) 68%, var(--card));
  }

  .cancelled {
    --b: var(--input);
  }

  .running {
    --b: var(--stage-now);
  }

  .plot {
    position: relative;
    margin-top: 16px;
    padding-left: 66px;
  }

  .mark {
    position: absolute;
    right: 0;
    left: 0;
    color: var(--text-muted);
    font-size: var(--text-xs);
    line-height: 16px;
  }

  .mark::after {
    position: absolute;
    top: 0;
    right: 0;
    left: 66px;
    height: 1px;
    background: color-mix(in oklab, var(--line) 60%, transparent);
    content: "";
  }

  .mark span {
    position: absolute;
    top: -8px;
    left: 0;
  }

  .zero::after {
    background: var(--input);
  }

  .zero span {
    top: -19px;
    color: var(--ink);
  }

  .zero span + span {
    top: 3px;
  }

  .days {
    position: relative;
    display: flex;
    gap: 14px;
    overflow-x: auto;
  }

  .day {
    display: grid;
    flex: 1 0 0;
    gap: 8px;
    align-content: start;
    min-width: 4rem;
    max-width: max(8.5rem, calc(var(--bars) * 32px));
  }

  .day p {
    color: var(--text-muted);
    font-size: var(--text-xs);
  }

  .day b {
    color: var(--ink);
    font-weight: 600;
  }

  .bars {
    display: flex;
  }

  .bar {
    position: relative;
    flex: 1;
    min-width: 4px;
    max-width: 32px;
    padding: 0;
  }

  .bar i {
    position: absolute;
    left: 50%;
    width: min(16px, calc(100% - 2px));
    border-radius: 0 0 var(--corner-small) var(--corner-small);
    background: var(--b);
    transform: translateX(-50%);
  }

  .bar.up i {
    border-radius: var(--corner-small) var(--corner-small) 0 0;
  }

  .bar:hover i,
  .bar:focus-visible i {
    background: var(--ink);
  }

  .bar:focus-visible {
    outline: 2px solid var(--ring);
    outline-offset: -2px;
  }

  .readout {
    min-height: 20px;
    margin-top: 10px;
    padding-left: 66px;
    color: var(--text-muted);
    font-size: var(--text-sm);
  }

  @container runs (max-width: 560px) {
    .plot {
      padding-left: 58px;
    }

    .mark::after {
      left: 58px;
    }

    .days {
      gap: 8px;
    }

    .readout {
      min-height: 40px;
      padding-left: 0;
    }
  }
</style>

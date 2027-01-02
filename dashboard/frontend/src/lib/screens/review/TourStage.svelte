<script lang="ts">
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import type { ReviewTourManifest } from "../../../api-types";
  import { mediaUrl, tourMedia, type WidthId } from "./reviewModel";
  import ScenarioRail from "./ScenarioRail.svelte";
  import ScreenPairs from "./ScreenPairs.svelte";

  let { tour, effort, phase }: { tour: ReviewTourManifest; effort: string; phase: string } = $props();

  let index = $state(0);
  const scenarios = $derived(tour.scenarios ?? []);
  const scenario = $derived(scenarios[index]);
  const railItems = $derived(scenarios.map((item) => ({ id: item.id, title: item.sentence })));
  const media = $derived(scenario ? tourMedia(tour, scenario) : null);
  const initialWidth = $derived<WidthId>(
    scenario?.images?.some((image) => image.width === 1280) === false ? "390" : "1280",
  );
  const clip = $derived(scenario ? mediaUrl(effort, phase, tour.revision, scenario.clip) : "");
  const screenshot = $derived(
    scenario?.screenshot ? mediaUrl(effort, phase, tour.revision, scenario.screenshot) : "",
  );
</script>

{#if scenario && media}
  <section class="tour" data-review-tour aria-label="Tour">
    <SectionHeading title="Tour" />
    <div class="surface frame" class:with-rail={scenarios.length > 1}>
      {#if scenarios.length > 1}
        <ScenarioRail
          items={railItems}
          {index}
          onselect={(position) => (index = position)}
          marker="tour"
        />
      {/if}
      <article class="stage" data-tour-scenario={scenario.id}>
        <header class="head">
          <h3 aria-live="polite">{scenario.sentence}</h3>
          {#if scenario.result === "failed" && scenario.error}
            <p class="error" data-tour-error>{scenario.error}</p>
          {/if}
        </header>
        <video
          class="clip"
          src={clip}
          controls
          muted
          playsinline
          preload="metadata"
          aria-label={scenario.sentence}
          data-tour-clip
        ></video>
        {#if scenario.result === "failed" && screenshot}
          <img class="failure" src={screenshot} alt="Failure of {scenario.sentence}" loading="lazy" decoding="async" />
        {/if}
        {#key scenario.id}
          <ScreenPairs
            media={media}
            {effort}
            {phase}
            initialWidth={initialWidth}
            showHeading={false}
            allowUnchanged={false}
            marker="tour"
          />
        {/key}
      </article>
    </div>
  </section>
{/if}

<style>
  .tour {
    display: grid;
    gap: 12px;
    min-width: 0;
  }

  .frame {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    overflow: hidden;
    min-width: 0;
  }

  .frame.with-rail {
    grid-template-columns: minmax(0, 240px) minmax(0, 1fr);
  }

  .stage {
    container: tour-stage / inline-size;
    display: grid;
    gap: 14px;
    align-content: start;
    min-width: 0;
    padding: 16px 18px;
  }

  .head {
    display: grid;
    gap: 4px;
    min-width: 0;
  }

  h3,
  .error {
    margin: 0;
    overflow-wrap: anywhere;
  }

  h3 {
    font-size: var(--text-base);
    font-weight: 680;
  }

  .error {
    color: var(--fail);
    font-size: var(--text-sm);
  }

  .clip,
  .failure {
    display: block;
    width: 100%;
    border-radius: var(--radius);
    background: var(--muted);
    box-shadow:
      0 0 0 1px var(--border),
      var(--lift);
  }

  .clip {
    aspect-ratio: 8 / 5;
  }

  .failure {
    height: auto;
  }

  @media (max-width: 720px) {
    .frame.with-rail {
      grid-template-columns: minmax(0, 1fr);
    }
  }
</style>

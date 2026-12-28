<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import Hammer from "@lucide/svelte/icons/hammer";
  import Play from "@lucide/svelte/icons/play";
  import Search from "@lucide/svelte/icons/search";
  import UserRound from "@lucide/svelte/icons/user-round";
  import { Button } from "$lib/components/ui/button/index.js";
  import FilterChips from "$lib/parts/FilterChips.svelte";
  import SectionHeading from "$lib/parts/SectionHeading.svelte";
  import Status from "$lib/parts/Status.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { getJson } from "../../api";
  import type { RepairsResponse } from "../../api-types";
  import { relativeTime } from "../../hubText";
  import CopyPrompt from "./CopyPrompt.svelte";

  let data = $state<RepairsResponse | null>(null);
  let error = $state("");
  let visibility = $state<"open" | "closed">("open");
  let area = $state<string | null>(null);
  const icons = { "needs-you": UserRound, "needs-repro": Search, ready: Play, fixing: Hammer, closed: Check };
  const lines = {
    "needs-you": "Check the proof for",
    "needs-repro": "Not reproduced yet",
    ready: "Reproduced",
    fixing: "Building",
    closed: "Fixed by",
  };
  const groups = $derived(data?.groups ?? []);
  const repairs = $derived(groups.flatMap((group) => group.repairs));
  const areas = $derived([...new Map(repairs.map((repair) => [repair.area, repair.area_title]))].sort((a, b) => a[1].localeCompare(b[1])));
  const visible = $derived(groups
    .filter((group) => (group.stage === "closed") === (visibility === "closed"))
    .map((group) => ({ ...group, repairs: group.repairs.filter((repair) => area === null || area === repair.area) }))
    .filter((group) => group.repairs.length));
  const closed = $derived(groups.find((group) => group.stage === "closed")?.repairs.length ?? 0);

  $effect(() => {
    polling.generation;
    const controller = new AbortController();
    void getJson<RepairsResponse>("repairs", { signal: controller.signal }).then((result) => {
      if (controller.signal.aborted) return;
      data = result;
      error = "";
    }).catch((cause: unknown) => {
      if (!controller.signal.aborted) error = String(cause);
    });
    return () => controller.abort();
  });
</script>

<section class="page repairs" data-repairs-index>
  <h1>Repairs</h1>
  {#if error}
    <p class="error-note" role="alert">Repairs unavailable. {error}</p>
  {:else if !data}
    <p class="empty-note" role="status">Loading repairs…</p>
  {:else}
    <div class="tools">
      <FilterChips label="State" bind:value={visibility} options={[
        { value: "open", label: "Open", count: repairs.length - closed },
        { value: "closed", label: "Closed", count: closed },
      ]} />
      <select class="control" aria-label="Filter by area" bind:value={area}>
        <option value={null}>All areas</option>
        {#each areas as [key, label] (key)}<option value={key}>{label}</option>{/each}
      </select>
    </div>
    {#each visible as group (group.stage)}
      {@const Icon = icons[group.stage]}
      <section class="group" aria-label={group.title}>
        <div class="group-head">
          <span class="tile" data-stage={group.stage}><Icon size={15} aria-hidden="true" /></span>
          <SectionHeading title={group.title} count={group.repairs.length} />
        </div>
        <ul class="surface surface-list">
          {#each group.repairs as repair (repair.slug)}
            {@const href = `#/repairs/${encodeURIComponent(repair.slug)}`}
            <li>
              <div class="what">
                <a class="title" {href}>{repair.title}</a>
                <p>
                  {#if repair.proof_failure}
                    <Status tone="bad">Proof failed</Status>
                  {:else if repair.phase || (repair.stage !== "closed" && repair.stage !== "needs-you")}
                    {lines[repair.stage]}
                  {:else}
                    {repair.reason}
                  {/if}
                  {#if repair.phase}<a class="explorer-link" href={repair.phase.href}>{repair.phase.title}</a>{/if}
                </p>
              </div>
              <div class="aside">
                <div class="facts"><span>{repair.area_title}</span><span>{relativeTime(repair.recorded_at)}</span></div>
                {#if repair.stage === "needs-you"}<Button size="xs" class="pointer-coarse:min-h-11" {href}>Review</Button>
                {:else if repair.prompt}<CopyPrompt prompt={repair.prompt} />{/if}
              </div>
            </li>
          {/each}
        </ul>
      </section>
    {:else}
      <p class="empty-note">No repairs match these filters.</p>
    {/each}
  {/if}
</section>

<style>
  .repairs, .group, .what, .aside { display: grid; min-width: 0; }
  .repairs { gap: 24px; }
  .group { gap: 12px; }
  .what { flex: 1 1 12rem; gap: 5px; overflow-wrap: anywhere; }
  .aside { justify-items: end; gap: 8px; }
  .tools, .group-head, li, .facts { display: flex; align-items: center; }
  .tools { flex-wrap: wrap; justify-content: space-between; gap: 8px; }
  .group-head { gap: 10px; }
  li { flex-wrap: wrap; gap: 12px 24px; padding-block: 15px; }
  .facts { flex-wrap: wrap; gap: 4px 14px; font-size: var(--text-xs); color: var(--text-muted); }
  p { color: var(--text-muted); margin: 0; }
  .title { justify-self: start; font-weight: 600; }
  a:hover { text-decoration: underline; text-underline-offset: 3px; }
  .tile { --tone: var(--text-muted); display: grid; place-items: center; width: 30px; height: 30px; border-radius: var(--radius); color: var(--tone); background: color-mix(in oklab, var(--tone) 16%, transparent); }
  .tile[data-stage="needs-you"], .tile[data-stage="fixing"] { --tone: var(--stage-now-text); }
  .tile[data-stage="closed"] { --tone: var(--stage-done-text); }
  @media (width <= 37.5rem) { .aside { flex: 1 0 100%; grid-template-columns: 1fr auto; align-items: center; justify-items: start; } }
  @media (pointer: coarse) { .title { min-height: 44px; align-content: center; } }
</style>

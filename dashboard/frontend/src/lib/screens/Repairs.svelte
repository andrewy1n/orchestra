<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import Hammer from "@lucide/svelte/icons/hammer";
  import Play from "@lucide/svelte/icons/play";
  import Search from "@lucide/svelte/icons/search";
  import UserRound from "@lucide/svelte/icons/user-round";
  import ItemList, { type ListGroup } from "$lib/parts/ItemList.svelte";
  import { polling } from "$lib/state/polling.svelte";
  import { getJson } from "../../api";
  import type { RepairDetail, RepairsResponse } from "../../api-types";

  let data = $state<RepairsResponse | null>(null);
  let error = $state("");
  const marks: Record<RepairDetail["stage"], Pick<ListGroup, "icon" | "tone">> = {
    "needs-you": { icon: UserRound, tone: "now" },
    "needs-repro": { icon: Search, tone: "dim" },
    ready: { icon: Play, tone: "dim" },
    fixing: { icon: Hammer, tone: "now" },
    closed: { icon: Check, tone: "done" },
  };
  const lines: Record<RepairDetail["stage"], string> = {
    "needs-you": "Check the proof for",
    "needs-repro": "Not reproduced yet",
    ready: "Reproduced",
    fixing: "Building",
    closed: "Fixed by",
  };

  function line(repair: RepairDetail): string {
    if (repair.proof_failure) return "Proof failed in";
    if (repair.phase || (repair.stage !== "closed" && repair.stage !== "needs-you")) return lines[repair.stage];
    return repair.reason;
  }

  const groups = $derived<ListGroup[]>(
    (data?.groups ?? []).map((group) => ({
      id: group.stage,
      title: group.title,
      open: group.stage !== "closed",
      ...marks[group.stage],
      rows: group.repairs.map((repair) => ({
        key: repair.slug,
        href: `#/repairs/${encodeURIComponent(repair.slug)}`,
        title: repair.title,
        line: line(repair),
        link: repair.phase ? { href: repair.phase.href, title: repair.phase.title } : null,
        area: repair.area,
        areaTitle: repair.area_title,
        recordedAt: repair.recorded_at,
      })),
    })),
  );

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

{#if error}
  <section class="page" data-repairs-index>
    <h1>Repairs</h1>
    <p class="error-note" role="alert">Repairs unavailable. {error}</p>
  </section>
{:else if !data}
  <section class="page" data-repairs-index>
    <h1>Repairs</h1>
    <p class="empty-note" role="status">Loading repairs…</p>
  </section>
{:else}
  <ItemList title="Repairs" noun="repairs" {groups} data-repairs-index />
{/if}

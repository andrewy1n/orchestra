<script lang="ts">
  import Boxes from "@lucide/svelte/icons/boxes";
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import { Button } from "$lib/components/ui/button/index.js";
  import LoadingLines from "$lib/parts/loading/LoadingLines.svelte";
  import Status from "$lib/parts/Status.svelte";
  import {
    environments,
    loadEnvironmentLogs,
    runEnvironmentAction,
  } from "$lib/state/environments.svelte";
  import { phase } from "$lib/state/phase.svelte";
  import EnvFacts, { type EnvFact } from "./EnvFacts.svelte";
  import {
    canControl,
    cleanupLabel,
    healthSummary,
    isolationLabel,
    ownerLabel,
    sandboxLabel,
  } from "./environmentModel";

  const effort = $derived(phase.page?.effort ?? "");
  const phaseName = $derived(phase.page?.phase ?? "");
  const row = $derived(environments.phaseRow(effort, phaseName));
  const summary = $derived(
    environments.status === "loading"
      ? ""
      : environments.status === "error"
        ? environments.error || "Environment unavailable"
        : healthSummary(row),
  );
  const logs = $derived(row ? environments.logs[row.id] : undefined);
  const logError = $derived(row ? environments.logError[row.id] : "");
  const controllable = $derived(canControl(row));
  const identity = $derived.by((): EnvFact[] => {
    if (!row) return [];
    const facts: EnvFact[] = [];
    if (row.branch) facts.push({ label: "Branch", value: row.branch, copy: true });
    if (row.worktree) facts.push({ label: "Worktree", value: row.worktree, copy: true });
    return facts;
  });
  const runtime = $derived.by((): EnvFact[] => {
    if (!row) return [];
    const facts: EnvFact[] = [];
    if (ownerLabel(row)) facts.push({ label: "Owner", value: ownerLabel(row) });
    if (sandboxLabel(row)) facts.push({ label: "Sandbox", value: sandboxLabel(row) });
    if (isolationLabel(row)) facts.push({ label: "Database", value: isolationLabel(row) });
    if (row.seed) facts.push({ label: "Seed", value: row.seed });
    if (cleanupLabel(row)) {
      facts.push({ label: "Cleanup", value: cleanupLabel(row), cleanup: true });
    }
    return facts;
  });
  const unavailableNote = $derived.by(() => {
    if (!row || row.availability === "available") return "";
    const note = row.reason || "Environment unavailable";
    return note === summary ? "" : note;
  });

  let open = $state(true);
  let confirmStop = $state(false);
  let panel: HTMLElement | undefined = $state();
  let shownLogs = $state("");

  $effect(() => {
    const current = row;
    if (!current) return;
    if (environments.consumeFocus(effort, phaseName)) {
      open = true;
      queueMicrotask(() => panel?.focus());
    }
  });

  $effect(() => {
    const current = row;
    if (!current || !open) return;
    void loadEnvironmentLogs(current.id);
  });

  async function act(action: "stop" | "restart") {
    if (!row) return;
    if (action === "stop" && !confirmStop) {
      confirmStop = true;
      return;
    }
    confirmStop = false;
    await runEnvironmentAction(row, action, action === "stop");
  }
</script>

<details
  class="surface phase-environment"
  data-phase-environment
  bind:open
  bind:this={panel}
  tabindex="-1"
>
  <summary>
    <span class="env-summary-title">
      <Boxes size={15} aria-hidden="true" />
      <strong>Phase environment</strong>
    </span>
    <span
      class="env-health"
      data-environment-health
      data-tone={row?.state === "healthy" ? "ok" : row?.state === "failed" ? "bad" : "dim"}
    >{summary}</span>
    {#if environments.stale}<span class="env-stale">Stale</span>{/if}
    <span class="env-chevron"><ChevronDown size={16} aria-hidden="true" /></span>
  </summary>
  {#if environments.status === "error" && !row}
    <p class="error-note" role="alert" data-environment-error>{environments.error}</p>
  {:else if environments.status === "loading" && !row}
    <div class="env-body"><LoadingLines label="environment" lines={3} /></div>
  {:else if !row}
    <p class="empty-note" data-environment-missing>Environment data is missing.</p>
  {:else}
    <div class="env-body">
      <EnvFacts facts={identity} />
      <EnvFacts facts={runtime} />
      {#if row.availability !== "available"}
        {#if unavailableNote}
          <p class="empty-note" data-environment-unavailable>{unavailableNote}</p>
        {/if}
      {:else if !row.services.length}
        <p class="empty-note" data-environment-no-services>
          {row.state === "starting" ? "Starting…" : "No services"}
        </p>
      {:else}
        <ul class="env-services" data-environment-services>
          {#each row.services as service (service.name)}
            <li>
              <div class="env-service">
                <strong>{service.name}</strong>
                <Status tone={service.health === "healthy" ? "ok" : service.health === "failed" ? "bad" : "dim"}>
                  {service.health}
                </Status>
                {#if service.url}
                  <code>{service.url}</code>
                {:else}
                  <span></span>
                {/if}
                <button
                  type="button"
                  class="env-log-toggle"
                  aria-expanded={shownLogs === service.name}
                  onclick={() => (shownLogs = shownLogs === service.name ? "" : service.name)}
                >{shownLogs === service.name ? "Hide logs" : "Logs"}</button>
              </div>
              {#if shownLogs === service.name}
                <pre class="env-logs" data-environment-logs={service.name}>{
                  logs?.chunks.find((chunk) => chunk.service === service.name)?.text ||
                  logError ||
                  "No logs yet."
                }</pre>
              {/if}
            </li>
          {/each}
        </ul>
      {/if}
      {#if row.owner_class === "job"}
        <p class="empty-note" data-environment-owned>Delivery owns this environment. Start and stop stay with the job.</p>
      {:else if controllable}
        <div class="env-actions">
          {#if confirmStop}
            <p data-stop-confirm>
              Stop services in {row.worktree}? {row.stop_disclosure || "The app will disconnect."}
            </p>
            <Button type="button" variant="outline" size="sm" onclick={() => (confirmStop = false)}>Cancel</Button>
            <Button
              type="button"
              size="sm"
              data-stop-services
              disabled={environments.busyId === row.id}
              onclick={() => void act("stop")}
            >Stop services</Button>
          {:else}
            {#if row.actions.includes("stop")}
              <Button type="button" variant="outline" size="sm" onclick={() => void act("stop")}>Stop services</Button>
            {/if}
            {#if row.actions.includes("restart")}
              <Button
                type="button"
                variant="outline"
                size="sm"
                data-restart-services
                disabled={environments.busyId === row.id}
                onclick={() => void act("restart")}
              >Restart</Button>
            {/if}
          {/if}
        </div>
      {:else if row.actions.includes("start")}
        <p class="empty-note">Start the dev server in Review.</p>
      {/if}
      {#if environments.actionError}
        <p class="error-note" role="alert" data-environment-action-error>{environments.actionError}</p>
      {/if}
    </div>
  {/if}
</details>

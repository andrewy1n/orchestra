<script lang="ts">
  import { Button } from "$lib/components/ui/button/index.js";
  import Status from "$lib/parts/Status.svelte";
  import {
    environments,
    loadEnvironmentLogs,
    runEnvironmentAction,
  } from "$lib/state/environments.svelte";
  import { phase } from "$lib/state/phase.svelte";
  import CopyValue from "./CopyValue.svelte";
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
      ? "Loading environment…"
      : environments.status === "error"
        ? environments.error || "Environment unavailable"
        : healthSummary(row),
  );
  const logs = $derived(row ? environments.logs[row.id] : undefined);
  const logError = $derived(row ? environments.logError[row.id] : "");
  const controllable = $derived(canControl(row));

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
    <strong>Phase environment</strong>
    <span
      class="env-health"
      data-environment-health
      data-tone={row?.state === "healthy" ? "ok" : row?.state === "failed" ? "bad" : "dim"}
    >{summary}</span>
    {#if environments.stale}<span class="env-stale">Stale</span>{/if}
  </summary>
  {#if environments.status === "error" && !row}
    <p class="error-note" role="alert" data-environment-error>{environments.error}</p>
  {:else if environments.status === "loading" && !row}
    <p class="empty-note" role="status">Loading environment…</p>
  {:else if !row}
    <p class="empty-note" data-environment-missing>Environment data is missing.</p>
  {:else}
    <dl class="env-facts">
      {#if row.branch}
        <div><dt>Branch</dt><dd><CopyValue label="Branch" value={row.branch} /></dd></div>
      {/if}
      {#if row.worktree}
        <div><dt>Worktree</dt><dd><CopyValue label="Worktree" value={row.worktree} /></dd></div>
      {/if}
      {#if ownerLabel(row)}
        <div><dt>Owner</dt><dd>{ownerLabel(row)}</dd></div>
      {/if}
      {#if sandboxLabel(row)}
        <div><dt>Sandbox</dt><dd>{sandboxLabel(row)}</dd></div>
      {/if}
      {#if isolationLabel(row)}
        <div><dt>Database</dt><dd>{isolationLabel(row)}</dd></div>
      {/if}
      {#if row.seed}
        <div><dt>Seed</dt><dd>{row.seed}</dd></div>
      {/if}
      {#if cleanupLabel(row)}
        <div><dt>Cleanup</dt><dd data-environment-cleanup>{cleanupLabel(row)}</dd></div>
      {/if}
    </dl>
    {#if row.availability !== "available"}
      <p class="empty-note" data-environment-unavailable>{row.reason || "Environment unavailable"}</p>
    {:else if !row.services.length}
      <p class="empty-note" data-environment-no-services>
        {row.state === "starting" ? "Starting…" : "No services"}
      </p>
    {:else}
      <ul class="env-services" data-environment-services>
        {#each row.services as service (service.name)}
          <li>
            <strong>{service.name}</strong>
            <Status tone={service.health === "healthy" ? "ok" : service.health === "failed" ? "bad" : "dim"}>
              {service.health}
            </Status>
            {#if service.url}<code>{service.url}</code>{/if}
            <button
              type="button"
              class="env-log-toggle"
              aria-expanded={shownLogs === service.name}
              onclick={() => (shownLogs = shownLogs === service.name ? "" : service.name)}
            >{shownLogs === service.name ? "Hide logs" : "Logs"}</button>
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
  {/if}
</details>

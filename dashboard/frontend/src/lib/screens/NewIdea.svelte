<script lang="ts">
  import Plus from "@lucide/svelte/icons/plus";
  import { Button } from "$lib/components/ui/button/index.js";
  import * as Dialog from "$lib/components/ui/dialog/index.js";
  import AreaMenu, { type AreaOption } from "$lib/parts/AreaMenu.svelte";
  import { postJson } from "../../api";
  import type { IdeaDetail } from "../../api-types";
  import { ideaHintLine, ideaHintStage, ideaHintTitle } from "../../ideaStage";

  let {
    areas,
    oncreated,
  }: {
    areas: AreaOption[];
    oncreated: (idea: IdeaDetail) => void;
  } = $props();

  let open = $state(false);
  let title = $state("");
  let area = $state("");
  let problem = $state("");
  let success = $state("");
  let question = $state("");
  let error = $state("");
  let busy = $state(false);

  const options = $derived<AreaOption[]>([{ value: "", label: "No area" }, ...areas]);
  const fields = $derived({ problem, success, question });
  const stage = $derived(ideaHintStage(fields));
  const canAdd = $derived(title.trim() !== "" && !busy);

  function reset(): void {
    title = "";
    area = "";
    problem = "";
    success = "";
    question = "";
    error = "";
    busy = false;
  }

  async function submit(event: Event): Promise<void> {
    event.preventDefault();
    if (!title.trim()) return;
    busy = true;
    error = "";
    try {
      const created = await postJson<IdeaDetail>("ideas", {
        title: title.trim(),
        area: area || null,
        problem: problem.trim() || null,
        success: success.trim() || null,
        question: question.trim() || null,
      });
      open = false;
      oncreated(created);
    } catch (cause) {
      error = cause instanceof Error ? cause.message : String(cause);
    } finally {
      busy = false;
    }
  }
</script>

<Dialog.Root
  bind:open
  onOpenChange={(next) => {
    if (next) reset();
  }}
>
  <Dialog.Trigger>
    {#snippet child({ props })}
      <Button {...props} type="button" size="sm" class="pointer-coarse:min-h-11" data-new-idea>
        <Plus size={14} aria-hidden="true" />
        New idea
      </Button>
    {/snippet}
  </Dialog.Trigger>
  <Dialog.Content showCloseButton={false} class="new-idea-dialog sm:max-w-[540px]" data-new-idea-form>
    <Dialog.Header class="sr-only">
      <Dialog.Title>New idea</Dialog.Title>
      <Dialog.Description>Add an idea with a title. Problem, success and a question are optional.</Dialog.Description>
    </Dialog.Header>
    <form class="new-idea" onsubmit={(event) => void submit(event)}>
      <textarea
        class="title"
        name="title"
        rows="1"
        placeholder="Name your idea"
        aria-label="Title"
        bind:value={title}
        onkeydown={(event) => {
          if (event.key === "Enter") {
            event.preventDefault();
            if (title.trim()) (event.currentTarget.form as HTMLFormElement | null)?.requestSubmit();
          }
        }}
      ></textarea>
      <label>
        Problem
        <textarea class="control" name="problem" rows="2" placeholder="What is wrong or missing today?" bind:value={problem}></textarea>
      </label>
      <label>
        Success
        <textarea class="control" name="success" rows="2" placeholder="What can you see or do when it is finished?" bind:value={success}></textarea>
      </label>
      <label>
        Question
        <textarea class="control" name="question" rows="2" placeholder="Only if research must come first" bind:value={question}></textarea>
      </label>
      {#if error}<p class="error" role="alert" data-write-error>{error}</p>{/if}
      <div class="foot">
        <AreaMenu label="Area" bind:value={area} {options} />
        <div class="hint" aria-live="polite">
          <b>{ideaHintTitle(stage)}</b>
          {ideaHintLine(fields)}
        </div>
        <Button type="submit" size="sm" disabled={!canAdd}>Add idea</Button>
      </div>
    </form>
  </Dialog.Content>
</Dialog.Root>

<style>
  .new-idea {
    display: grid;
    gap: 16px;
  }

  .title {
    width: 100%;
    border: 0;
    outline: 0;
    resize: none;
    field-sizing: content;
    background: none;
    color: inherit;
    padding: 0;
    font-size: var(--text-xl);
    font-weight: 650;
    letter-spacing: -0.01em;
    line-height: 1.3;
  }

  .title::placeholder,
  textarea::placeholder {
    color: var(--text-muted);
  }

  label {
    display: grid;
    gap: 6px;
    color: var(--text-muted);
    font-size: var(--text-xs);
    font-weight: 600;
  }

  label:focus-within {
    color: var(--ink);
  }

  label .control {
    width: 100%;
    min-height: 40px;
    resize: vertical;
    font-weight: 400;
    color: var(--ink);
  }

  .foot {
    display: flex;
    align-items: center;
    gap: 16px;
    padding-top: 14px;
    border-top: 1px solid var(--border);
  }

  .hint {
    flex: 1;
    color: var(--text-muted);
    font-size: var(--text-xs);
    line-height: 1.4;
  }

  .hint b {
    display: block;
    color: var(--ink);
    font-weight: 550;
    font-size: var(--text-sm);
  }

  .error {
    margin: 0;
    color: var(--destructive);
    font-size: var(--text-xs);
  }
</style>

import { untrack } from "svelte";
import { getJson, postJson } from "../../api";
import type { PhaseMergeResponse, PhaseReviewResponse } from "../../api-types";
import {
	type MergeControl,
	mergeBody,
	reviewPath,
} from "../screens/review/reviewModel";
import { phase } from "./phase.svelte";
import { polling } from "./polling.svelte";

class ReviewState {
	data = $state<PhaseReviewResponse | null>(null);
	error = $state("");
	acting = $state(false);
	actionError = $state("");
	key = "";
	private controller: AbortController | null = null;

	reset() {
		this.cancel();
		this.data = null;
		this.error = "";
		this.acting = false;
		this.actionError = "";
		this.key = "";
	}

	cancel() {
		this.controller?.abort();
		this.controller = null;
	}

	async load(key: string, path: string): Promise<void> {
		this.cancel();
		const own = new AbortController();
		this.controller = own;
		try {
			const data = await getJson<PhaseReviewResponse>(path, {
				signal: own.signal,
			});
			if (own.signal.aborted || this.key !== key) return;
			this.data = data;
			this.error = "";
		} catch (err: unknown) {
			if (own.signal.aborted || this.key !== key) return;
			this.data = null;
			this.error = err instanceof Error ? err.message : String(err);
		} finally {
			if (this.controller === own) this.controller = null;
		}
	}

	async act(control: MergeControl): Promise<void> {
		const page = phase.page;
		if (!page || this.acting) return;
		const key = this.key;
		this.acting = true;
		this.actionError = "";
		try {
			await postJson<PhaseMergeResponse>(
				"phase/merge",
				mergeBody(page.effort, page.phase, control),
			);
		} catch (err: unknown) {
			if (this.key === key)
				this.actionError = err instanceof Error ? err.message : String(err);
		}
		if (this.key === key) {
			await this.load(key, reviewPath(page.effort, page.phase));
			this.acting = false;
		}
	}
}

export const review = new ReviewState();

export function bindReview() {
	review.reset();
	const effort = $derived(phase.page?.effort ?? "");
	const subject = $derived(phase.page?.phase ?? "");
	const active = $derived(!!phase.payload?.detail.blueprint);

	$effect(() => {
		const on = active;
		const name = effort && subject ? `${effort}/${subject}` : "";
		void polling.generation;
		untrack(() => {
			if (!on || !name) {
				review.reset();
				return;
			}
			if (review.key !== name) review.reset();
			review.key = name;
			void review.load(name, reviewPath(effort, subject));
		});
	});

	$effect(() => () => review.reset());
}

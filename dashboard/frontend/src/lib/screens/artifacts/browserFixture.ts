import { mount } from "svelte";
import ArtifactPreview from "./ArtifactPreview.svelte";
import ArtifactThumb from "./ArtifactThumb.svelte";

const query = new URLSearchParams(location.search);
for (const [index, format] of query.getAll("format").entries()) {
	const id = `rec-fixture-${index + 1}`;
	const artifact = { id, format, url: `/api/artifacts/content?revision=${id}` };
	const target = document.createElement("section");
	target.dataset.fixture = id;
	document.body.append(target);
	if (query.has("thumbnail")) {
		mount(ArtifactThumb, { target, props: { artifact } });
	} else {
		mount(ArtifactPreview, { target, props: { artifact } });
	}
}

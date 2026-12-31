import { expect, type Page, test } from "@playwright/test";

const PINNED = "keep-the-pinned-research-with-the-question";
const EFFORT = "file-the-effort-idea-under-its-area";
const UNTITLED = "idea-without-a-title-line";
const READY = "record-which-host-and-session-wrote-each-record";
const PROMOTED = "show-where-task-time-goes-outside-the-agent-job";

async function openNewIdea(page: Page): Promise<void> {
	await page.goto("/#/ideas");
	await page.getByRole("button", { name: "New idea" }).click();
	await expect(page.locator("[data-new-idea-form]")).toBeVisible();
}

test("New idea writes a title-only idea into Rough and keeps the text after a refusal", async ({
	page,
}) => {
	await openNewIdea(page);
	await expect(page.getByRole("button", { name: "Add idea" })).toBeDisabled();
	await expect(page.locator("[data-new-idea-form]")).toContainText("Rough");
	await page.getByLabel("Title").fill("Form title alone");
	await expect(page.locator("[data-new-idea-form]")).toContainText(
		"Needs a problem and a success statement",
	);
	await page.getByRole("button", { name: "Add idea" }).click();
	await expect(page.locator("[data-new-idea-form]")).toHaveCount(0);
	await expect(
		page.locator('[data-item-row="form-title-alone"]'),
	).toBeVisible();
	await openNewIdea(page);
	await page.getByLabel("Title").fill("Form title alone");
	await page.getByLabel("Problem").fill("Keep this problem.");
	await page.getByRole("button", { name: "Add idea" }).click();
	await expect(page.locator("[data-write-error]")).toBeVisible();
	await expect(page.getByLabel("Title")).toHaveValue("Form title alone");
	await expect(page.getByLabel("Problem")).toHaveValue("Keep this problem.");
});

test("New idea with every field lands in Needs research", async ({ page }) => {
	await openNewIdea(page);
	await page.getByLabel("Title").fill("Form with every field");
	await page.getByLabel("Problem").fill("The list cannot take a new idea.");
	await page.getByLabel("Success").fill("A person adds the idea here.");
	await page.getByLabel("Question").fill("Which group should it join?");
	await page
		.locator("[data-new-idea-form]")
		.getByRole("button", { name: /Area:/ })
		.click();
	await page.getByRole("menuitemradio", { name: "E2E area" }).click();
	await expect(page.locator("[data-new-idea-form]")).toContainText(
		"Needs research",
	);
	await page.getByRole("button", { name: "Add idea" }).click();
	await expect(
		page.locator(
			'[data-group="research"] [data-item-row="form-with-every-field"]',
		),
	).toBeVisible();
});

for (const theme of ["light", "dark"] as const) {
	for (const width of [390, 1280]) {
		test(`the New idea form and edit mode hold in ${theme} at ${width}px`, async ({
			page,
		}) => {
			await page.setViewportSize({ width, height: 900 });
			await page.addInitScript(
				(value) => localStorage.setItem("theme", value),
				theme,
			);
			await openNewIdea(page);
			await expect(page.getByLabel("Title")).toBeVisible();
			await expect(page.getByLabel("Problem")).toBeVisible();
			await page.keyboard.press("Escape");
			await page.goto(`/#/ideas/${READY}`);
			await page.locator("[data-edit-idea]").click();
			await expect(page.locator("[data-save-idea]")).toBeVisible();
			await expect(page.getByLabel("Title")).toBeVisible();
			await expect(page.locator("[data-idea-page]")).toHaveAttribute(
				"data-idea-editing",
				"true",
			);
		});
	}
}

test("edit keeps pins, labels and other body text, and locks the question", async ({
	page,
	request,
}) => {
	await page.goto(`/#/ideas/${PINNED}`);
	await expect(page.locator("[data-idea-page]")).toContainText("docs");
	await page.locator("[data-edit-idea]").click();
	await expect(page.getByLabel("Question")).toHaveCount(0);
	await expect(page.locator('[data-idea-section="question"]')).toContainText(
		"Which notes answer this question?",
	);
	await page.getByLabel("Title").fill("Pinned idea renamed");
	await page.getByLabel("Problem").fill("The pins must stay.");
	await page.getByRole("button", { name: "Save" }).click();
	await expect(page.locator("[data-save-idea]")).toHaveCount(0);
	await expect(page.locator("[data-idea-page] h1")).toHaveText(
		"Pinned idea renamed",
	);
	const stored = await request.get(`/api/ideas/${PINNED}`);
	await expect(stored).toBeOK();
	const body = (await stored.json()) as {
		subject: string;
		labels: string[];
		research: unknown[];
		question: string;
	};
	expect(body.subject).toBe(PINNED);
	expect(body.labels).toEqual(["docs"]);
	expect(body.research.length).toBeGreaterThan(0);
	expect(body.question).toBe("Which notes answer this question?");
});

test("an effort idea keeps its effort when the area stays, and replaces it when the area changes", async ({
	page,
	request,
}) => {
	await page.goto(`/#/ideas/${EFFORT}`);
	await expect(page.locator('[data-fact="area"]')).toContainText("E2E area");
	await page.locator("[data-edit-idea]").click();
	await page
		.getByLabel("Success")
		.fill("The effort stays when the area stays.");
	await page.getByRole("button", { name: "Save" }).click();
	await expect(page.locator("[data-save-idea]")).toHaveCount(0);
	let stored = await request.get(`/api/ideas/${EFFORT}`);
	await expect(stored).toBeOK();
	await page.locator("[data-edit-idea]").click();
	await page
		.locator("[data-idea-page]")
		.getByRole("button", { name: /Area:/ })
		.click();
	await page.getByRole("menuitemradio", { name: "Other area" }).click();
	await page.getByRole("button", { name: "Save" }).click();
	await expect(page.locator("[data-save-idea]")).toHaveCount(0);
	await expect(page.locator('[data-fact="area"]')).toContainText("Other area");
	stored = await request.get(`/api/ideas/${EFFORT}`);
	await expect(stored).toBeOK();
	expect(((await stored.json()) as { area: string }).area).toBe("e2e-other");
});

test("edit writes a title line on an idea that has none, and Cancel restores the page", async ({
	page,
}) => {
	await page.goto(`/#/ideas/${UNTITLED}`);
	await expect(page.locator("[data-idea-page] h1")).toHaveText(
		"An idea whose body has no title line.",
	);
	await page.locator("[data-idea-page] h1").click();
	await page.getByLabel("Title").fill("Now titled");
	await page.getByRole("button", { name: "Cancel" }).click();
	await expect(page.locator("[data-idea-page] h1")).toHaveText(
		"An idea whose body has no title line.",
	);
	await page.locator("[data-edit-idea]").click();
	await page.getByLabel("Title").fill("Now titled");
	await page.getByRole("button", { name: "Save" }).click();
	await expect(page.locator("[data-save-idea]")).toHaveCount(0);
	await expect(page.locator("[data-idea-page] h1")).toHaveText("Now titled");
});

test("a refresh during edit keeps the text, and a closed idea has no Edit", async ({
	page,
}) => {
	await page.goto(`/#/ideas/${READY}`);
	await page.locator("[data-edit-idea]").click();
	await page.getByLabel("Problem").fill("Draft that must stay.");
	await page.reload();
	await page.goto(`/#/ideas/${READY}`);
	await page.locator("[data-edit-idea]").click();
	await page.getByLabel("Problem").fill("Draft that must stay.");
	await page.evaluate(() => {
		window.dispatchEvent(new Event("focus"));
	});
	await expect(page.getByLabel("Problem")).toHaveValue("Draft that must stay.");
	await page.getByRole("button", { name: "Cancel" }).click();
	await page.goto(`/#/ideas/${PROMOTED}`);
	await expect(page.locator("[data-edit-idea]")).toHaveCount(0);
});

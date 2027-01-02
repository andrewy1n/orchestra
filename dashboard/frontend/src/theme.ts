/**
 * Light/dark theme handling.
 *
 * Dark mode is expressed as the `dark` class on `<html>` so Tailwind's
 * class-based variant (declared in `app.css`) can switch the whole page.
 * The same element also carries `data-theme`, which selects the dashboard
 * color tokens (`html[data-theme="dark"]`). The chosen theme
 * is kept in `localStorage`; with none stored, a load starts dark and the OS
 * preference is ignored.
 */

export type Theme = "light" | "dark";

export const DEFAULT_THEME: Theme = "dark";

const STORAGE_KEY = "theme";

function defaultStorage(): Storage | null {
	try {
		return window.localStorage;
		// biome-ignore lint/plugin: blocked storage is a supported browser setting
	} catch {
		return null;
	}
}

/** The stored theme, or the default when none is stored, it is unknown, or storage fails. */
export function loadTheme(storage: Storage | null = defaultStorage()): Theme {
	try {
		const stored = storage?.getItem(STORAGE_KEY);
		return stored === "light" || stored === "dark" ? stored : DEFAULT_THEME;
		// biome-ignore lint/plugin: a failing storage loads the default theme
	} catch {
		return DEFAULT_THEME;
	}
}

/** Store `theme`; a failing storage is ignored. */
export function saveTheme(
	theme: Theme,
	storage: Storage | null = defaultStorage(),
): void {
	try {
		storage?.setItem(STORAGE_KEY, theme);
		// biome-ignore lint/plugin: the theme still applies when it cannot be stored
	} catch {}
}

/** The opposite theme. */
export function toggle(theme: Theme): Theme {
	return theme === "dark" ? "light" : "dark";
}

/** Apply `theme` to a root element (`<html>` by default). */
export function applyTheme(
	theme: Theme,
	root: HTMLElement | null = typeof document === "undefined"
		? null
		: document.documentElement,
): void {
	if (!root) return;
	const dark = theme === "dark";
	root.classList.toggle("dark", dark);
	root.dataset.theme = theme;
	root.style.colorScheme = theme;
}

export function currentTheme(
	root: HTMLElement = document.documentElement,
): Theme {
	return root.dataset.theme === "dark" ? "dark" : "light";
}

export function observeTheme(
	onChange: (theme: Theme) => void,
	root: HTMLElement = document.documentElement,
): () => void {
	const observer = new MutationObserver(() => onChange(currentTheme(root)));
	observer.observe(root, { attributes: true, attributeFilter: ["data-theme"] });
	return () => observer.disconnect();
}

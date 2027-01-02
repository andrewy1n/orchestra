/**
 * API surface for the web dashboard.
 *
 * The page is served by Vite; the JSON lives on the FastAPI server
 * (`dashboard.web`). In development the Vite dev server proxies `/api`
 * (see `vite.config.ts`), so the browser always talks to a same-origin
 * `/api` path and the server never has to send CORS headers.
 */

/** Where the FastAPI server listens during development. */
export const API_TARGET = "http://127.0.0.1:8765";

/** Same-origin prefix the Svelte app codes against. */
export const API_BASE = "/api";

/** The `/p/<id>` part of the page path, or an empty string for the launch project. */
export function projectPrefix(): string {
	if (typeof location === "undefined") return "";
	return /^\/p\/[^/]+/.exec(location.pathname)?.[0] ?? "";
}

/** Build an API URL for a route such as `snapshot`, in the project of this page. */
export function apiUrl(path: string): string {
	const clean = path.replace(/^\/+/, "");
	const base = `${projectPrefix()}${API_BASE}`;
	return clean ? `${base}/${clean}` : base;
}

export class ApiError extends Error {
	readonly status: number;

	constructor(message: string, status: number) {
		super(message);
		this.status = status;
	}
}

/** GET a JSON document from the API of this page's project. */
export function getJson<T>(path: string, init?: RequestInit): Promise<T> {
	return getUrl<T>(apiUrl(path), init);
}

/** GET a JSON document that does not depend on this page's project. */
export function getSharedJson<T>(path: string): Promise<T> {
	return getUrl<T>(`${API_BASE}/${path}`);
}

async function getUrl<T>(url: string, init?: RequestInit): Promise<T> {
	const response = await fetch(url, {
		headers: { accept: "application/json" },
		...init,
	});
	if (!response.ok) {
		throw new ApiError(
			`GET ${url} failed: ${response.status}`,
			response.status,
		);
	}
	return (await response.json()) as T;
}

/** Read `{error}` from a failed write response when present. */
async function errorMessage(
	response: Response,
	fallback: string,
): Promise<string> {
	try {
		const data: unknown = await response.json();
		if (
			data &&
			typeof data === "object" &&
			"error" in data &&
			typeof (data as { error: unknown }).error === "string" &&
			(data as { error: string }).error
		) {
			return (data as { error: string }).error;
		}
		// biome-ignore lint/plugin: the fallback already names the request and its status
	} catch {}
	return fallback;
}

/** POST a JSON body to the API. */
export async function postJson<T>(path: string, body: unknown): Promise<T> {
	const response = await fetch(apiUrl(path), {
		method: "POST",
		headers: { "content-type": "application/json", accept: "application/json" },
		body: JSON.stringify(body),
	});
	if (!response.ok) {
		const message = await errorMessage(
			response,
			`POST ${apiUrl(path)} failed: ${response.status}`,
		);
		throw new ApiError(message, response.status);
	}
	return (await response.json()) as T;
}

/// <reference types="vitest/config" />

import { fileURLToPath } from "node:url";
import { svelte } from "@sveltejs/vite-plugin-svelte";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vitest/config";
import { API_TARGET } from "./src/api.ts";

// The FastAPI server the dev server proxies to. Override for a custom port.
const preview = Boolean(process.env.ORCHESTRA_DEV_SERVICE);
const configured = process.env.DASHBOARD_API_TARGET;
if (preview && !configured) {
	throw new Error(
		"DASHBOARD_API_TARGET is required for an isolated dashboard preview",
	);
}
const target = configured ?? API_TARGET;

// https://vite.dev/config/
export default defineConfig({
	plugins: [
		svelte(),
		tailwindcss(),
		{
			name: "artifact-diagram-modules",
			configureServer(server) {
				server.middlewares.use((request, response, next) => {
					const path = request.url ?? "";
					if (
						request.headers.origin === "null" &&
						["/src/", "/node_modules/", "/@vite/", "/@id/", "/@fs/"].some(
							(prefix) => path.startsWith(prefix),
						)
					)
						response.setHeader("Access-Control-Allow-Origin", "null");
					next();
				});
			},
		},
	],
	build: {
		rollupOptions: {
			input: ["index.html", "artifact-diagram.html"],
		},
	},
	server: {
		host: "127.0.0.1",
		// The Svelte app talks to a same-origin `/api`; the dev server forwards it
		// to the FastAPI server so no CORS headers are involved.
		proxy: {
			"/api": { target, changeOrigin: false },
			"^/p/[^/]+/api/": { target, changeOrigin: false },
		},
	},
	test: {
		environment: "jsdom",
		include: ["src/**/*.test.ts"],
		setupFiles: ["src/testing/setup.ts"],
		testTimeout: 30000,
	},
	// Vitest runs in Node but the components are client code; resolve the
	// browser build of Svelte so `mount` works.
	resolve: {
		alias: { $lib: fileURLToPath(new URL("./src/lib", import.meta.url)) },
		conditions: process.env.VITEST ? ["browser"] : undefined,
	},
});

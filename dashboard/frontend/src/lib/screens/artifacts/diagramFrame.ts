import mermaid from "mermaid";

window.addEventListener(
	"message",
	async (event: MessageEvent<unknown>) => {
		const port = event.ports[0];
		const request = event.data;
		if (
			event.source !== window.parent ||
			!port ||
			!request ||
			typeof request !== "object" ||
			!("source" in request) ||
			typeof request.source !== "string"
		)
			return;

		try {
			mermaid.initialize({
				startOnLoad: false,
				securityLevel: "strict",
				htmlLabels: false,
				suppressErrorRendering: true,
				secure: [
					...(mermaid.mermaidAPI.defaultConfig.secure ?? []),
					"securityLevel",
					"htmlLabels",
					"themeCSS",
					"themeVariables",
					"suppressErrorRendering",
				],
				theme: "dark" in request && request.dark === true ? "dark" : "default",
			});
			const { svg } = await mermaid.render("artifact-diagram", request.source);
			port.postMessage({ svg });
		} catch (error: unknown) {
			port.postMessage({
				error:
					error && typeof error === "object" && "message" in error
						? String(error.message)
						: String(error),
			});
		} finally {
			port.close();
		}
	},
	{ once: true },
);

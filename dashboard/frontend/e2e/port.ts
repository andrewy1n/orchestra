import net from "node:net";

export async function allocateLoopbackPort(): Promise<number> {
	return await new Promise((resolve, reject) => {
		const server = net.createServer();
		server.once("error", reject);
		server.listen(0, "127.0.0.1", () => {
			const address = server.address();
			if (address === null || typeof address === "string") {
				server.close();
				reject(new Error("cannot allocate a loopback port"));
				return;
			}
			const port = address.port;
			server.close((error) => {
				if (error) reject(error);
				else resolve(port);
			});
		});
	});
}

let pending: Promise<number> | undefined;

async function resolveE2ePort(): Promise<number> {
	const explicit = process.env.E2E_PORT;
	if (explicit !== undefined && explicit !== "") {
		const port = Number(explicit);
		if (!Number.isInteger(port) || port <= 0) {
			throw new Error(`invalid E2E_PORT: ${explicit}`);
		}
		return port;
	}
	const port = await allocateLoopbackPort();
	process.env.E2E_PORT = String(port);
	return port;
}

export async function e2ePort(): Promise<number> {
	pending ??= resolveE2ePort();
	return await pending;
}

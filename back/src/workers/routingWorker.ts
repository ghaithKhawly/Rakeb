import { parentPort } from "node:worker_threads";

import { runWeightedAStar } from "./routingAStar.js";
import type {
  RoutingWorkerRequest,
  RoutingWorkerResponse,
} from "./routingWorkerTypes.js";

if (!parentPort) {
  throw new Error("routingWorker must run inside a worker thread");
}

const port = parentPort;

port.on("message", async (message: RoutingWorkerRequest) => {
  try {
    const response: RoutingWorkerResponse = { id: message.id, result: await runWeightedAStar(message.payload) };

    port.postMessage(response);
  } catch (error) {
    port.postMessage({
      id: message.id,
      error: error instanceof Error ? error.message : String(error),
    } satisfies RoutingWorkerResponse);
  }
});

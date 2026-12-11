// Runs the real back/src/workers/routingWorker.ts on a 5-node, single-route toy graph
// to show the negative transfer-cost cycle.
// Usage (needs back/node_modules for tsx):  cd back && npm install && node ../research/negative_cost_repro.mjs
import { Worker } from "node:worker_threads";
import { fileURLToPath } from "node:url";
import path from "node:path";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const WORKER = path.resolve(HERE, "../back/src/workers/routingWorker.ts");

const nodes = Array.from({ length: 5 }, (_, i) => ({
  id: i + 1,
  latitude: 33.5,
  longitude: 36.28 + i * 0.0033, // ~300 m apart
}));
const edges = [];
let id = 1;
for (let i = 1; i < 5; i += 1) {
  for (const [a, b] of [[i, i + 1], [i + 1, i]]) {
    edges.push({ id: id++, from_node: a, to_node: b, route_id: 1,
      travel_time: 45, distance_km: 0.3, geom: null });
  }
}
const graph = {
  routes: [{ id: 1, name: "toy", type: "bus", avg_speed_kmh: 25, base_price: 3000,
    frequency_minutes: null, crowding_tendency: "medium" }],
  nodes, edges,
  routeNodes: nodes.map((n, i) => ({ route_id: 1, node_id: n.id, sequence_order: i })),
  loadedAt: "t", graphVersion: "toy",
};

const norm = (w) => {
  const s = Object.values(w).reduce((a, b) => a + b, 0);
  return Object.fromEntries(Object.entries(w).map(([k, v]) => [k, v / s]));
};
const balanced = { speed: 0.2, crowding: 0.2, price: 0.2, transfer: 0.2, walking: 0.2 };
// Same arithmetic as buildAlternativeProfiles() "fewer_transfers" in back/src/routes/utils/busUtils.ts
const fewerTransfers = norm({ ...balanced, transfer: 0.2 * 5, walking: 0.2 * 1.1, speed: 0.2 * 0.85 });

const baseConfig = {
  maxWalkingDistanceM: 400, maxTotalWalkingDistanceM: 1000, maxWalkingNeighbors: 12,
  maxBusTransfers: 5, walkingSpeedMps: 1.25,
};
const metricsNoFeedback = [{ routeId: 1, effectivePrice: null, effectiveSpeedScore: null,
  effectiveCrowdingScore: null, effectiveSlownessMultiplier: null,
  activeDriverCount: 0, maxActiveBuses: 1, availabilityRatio: 1 }];
const metricsGoodFeedback = [{ ...metricsNoFeedback[0], effectiveSpeedScore: 5, effectiveCrowdingScore: 1 }];

const cases = [
  ["balanced profile, no feedback", balanced, metricsNoFeedback],
  ["'Fewer Transfers' profile, no feedback", fewerTransfers, metricsNoFeedback],
  ["balanced profile, route rated fast + empty", balanced, metricsGoodFeedback],
];

for (const [label, weights, routeMetrics] of cases) {
  const worker = new Worker(WORKER, { execArgv: ["--import", "tsx"] });
  const t0 = Date.now();
  const res = await new Promise((resolve) => {
    worker.once("message", resolve);
    worker.postMessage({ id: 1, payload: {
      graph, routeMetrics, walkingMode: "dynamic",
      from: { lat: 33.5, lng: 36.2799 }, to: { lat: 33.5, lng: 36.2933 },
      config: { ...baseConfig, weights },
    } });
  });
  await worker.terminate();
  const ms = Date.now() - t0;
  if (res.error) {
    console.log(`${label}: FAILED in ${ms} ms -> ${res.error.slice(0, 120)}`);
  } else {
    const r = res.result;
    console.log(`${label}: OK in ${ms} ms, totalCost=${r.totalCost.toFixed(3)}, transferComponent=${r.components.transfer.toFixed(3)}, segments=${r.segments.map((s) => s.mode).join(">")}`);
  }
}

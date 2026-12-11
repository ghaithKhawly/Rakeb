import type {
  EffectiveRoutingConfig,
  RouteLiveMetricForRouting,
  RoutingGraphEdge,
  RoutingGraphSnapshot,
  RoutingPreferenceWeights,
  RoutingWorkerPayload,
} from "../../../../types/navigation";
import * as backConstants from "../../constants/routingConstants";
import * as sharedConstants from "../../../../shared/routingConstants";
import {
  DEFAULT_ROUTING_CONFIG,
  DEFAULT_ROUTING_WEIGHTS,
  buildAlternativeProfiles,
  normalizeWeights,
} from "../../routes/utils/busUtils";
import { runWeightedAStar } from "../routingAStar";
import {
  buildBusEdge,
  buildWalkingEdge,
  computeCost,
  cumulativeTransferPenalty,
  marginalTransferPenalty,
} from "../routingWorkerHelpers";
import type { RouteMetricsById } from "../routingWorkerTypes";

const { MIN_EDGE_COST, TRANSFER_EXP_COEFF, TRANSFER_EXP_RATE } = backConstants;

const UNIFORM_WEIGHTS: RoutingPreferenceWeights = {
  speed: 0.2,
  crowding: 0.2,
  price: 0.2,
  transfer: 0.2,
  walking: 0.2,
};

function makeConfig(weights: RoutingPreferenceWeights, overrides: Partial<EffectiveRoutingConfig> = {}): EffectiveRoutingConfig {
  return { ...DEFAULT_ROUTING_CONFIG, weights, ...overrides };
}

function makeMetric(overrides: Partial<RouteLiveMetricForRouting> = {}): RouteLiveMetricForRouting {
  return {
    routeId: 1,
    effectivePrice: null,
    effectiveSpeedScore: null,
    effectiveCrowdingScore: null,
    effectiveSlownessMultiplier: null,
    activeDriverCount: 0,
    maxActiveBuses: 1,
    availabilityRatio: 1,
    ...overrides,
  };
}

const busEdge: RoutingGraphEdge = {
  id: 1,
  from_node: 1,
  to_node: 2,
  route_id: 1,
  travel_time: 45,
  distance_km: 0.3,
  geom: null,
};

describe("routing constants", () => {
  test("back and shared constant files stay in sync", () => {
    expect({ ...sharedConstants }).toEqual({ ...backConstants });
  });
});

describe("transfer penalty", () => {
  test("first two transfers are free, exponential from the third", () => {
    expect(cumulativeTransferPenalty(0)).toBe(0);
    expect(cumulativeTransferPenalty(1)).toBe(0);
    expect(cumulativeTransferPenalty(2)).toBe(0);
    expect(cumulativeTransferPenalty(3)).toBeCloseTo(TRANSFER_EXP_COEFF * (Math.exp(TRANSFER_EXP_RATE) - 1), 12);
    expect(cumulativeTransferPenalty(4)).toBeCloseTo(TRANSFER_EXP_COEFF * (Math.exp(2 * TRANSFER_EXP_RATE) - 1), 12);
  });

  test("marginal penalty is never negative, even for misconfigured coeff/rate", () => {
    const params: Array<[number, number]> = [
      [TRANSFER_EXP_COEFF, TRANSFER_EXP_RATE],
      [0, TRANSFER_EXP_RATE],
      [TRANSFER_EXP_COEFF, 0],
      [-1, TRANSFER_EXP_RATE],
      [TRANSFER_EXP_COEFF, -1],
      [5, 3],
    ];
    for (const [coeff, rate] of params) {
      for (let k = 0; k <= 10; k += 1) {
        expect(marginalTransferPenalty(k, coeff, rate)).toBeGreaterThanOrEqual(0);
      }
    }
  });

  test("marginal penalties telescope to the cumulative penalty", () => {
    for (let total = 0; total <= 8; total += 1) {
      let sum = 0;
      for (let k = 1; k <= total; k += 1) {
        sum += marginalTransferPenalty(k);
      }
      expect(sum).toBeCloseTo(cumulativeTransferPenalty(total), 12);
    }
  });

  test("only the edge that switches bus routes carries a transfer component", () => {
    const metrics: RouteMetricsById = new Map([[1, makeMetric()]]);
    const config = makeConfig(UNIFORM_WEIGHTS);

    for (let accumulated = 0; accumulated <= 5; accumulated += 1) {
      // Riding along the same route.
      expect(buildBusEdge(busEdge, 1, accumulated, metrics, config).components.transfer).toBe(0);
      // Boarding after a walk / at trip start.
      expect(buildBusEdge(busEdge, null, accumulated, metrics, config).components.transfer).toBe(0);
    }

    // Switching from route 7 to route 1: transfers #1 and #2 free, #3 and #4 pay the marginal.
    expect(buildBusEdge(busEdge, 7, 0, metrics, config).components.transfer).toBe(0);
    expect(buildBusEdge(busEdge, 7, 1, metrics, config).components.transfer).toBe(0);
    expect(buildBusEdge(busEdge, 7, 2, metrics, config).components.transfer)
      .toBeCloseTo(cumulativeTransferPenalty(3), 12);
    expect(buildBusEdge(busEdge, 7, 3, metrics, config).components.transfer)
      .toBeCloseTo(cumulativeTransferPenalty(4) - cumulativeTransferPenalty(3), 12);
  });
});

describe("edge costs", () => {
  const baseWeightSets: RoutingPreferenceWeights[] = [
    DEFAULT_ROUTING_WEIGHTS,
    { speed: 0, crowding: 0, price: 0, transfer: 0, walking: 0 },
    { speed: 0, crowding: 0, price: 0, transfer: 1, walking: 0 },
    { speed: 1, crowding: 0, price: 0, transfer: 0, walking: 0 },
    { speed: 0, crowding: 1, price: 0, transfer: 0, walking: 0 },
    { speed: 0, crowding: 0, price: 0, transfer: 0, walking: 1 },
    { speed: 5, crowding: 0.1, price: 0.1, transfer: 5, walking: 0.1 },
  ];
  const profiles = baseWeightSets.flatMap((weights) => buildAlternativeProfiles(weights));

  const speedScores: Array<number | null> = [null, 1, 2, 3, 4, 5];
  const crowdScores: Array<number | null> = [null, 1, 2, 3, 4, 5];
  const availabilities = [0, 0.25, 0.5, 0.75, 1];
  const prices: Array<number | null> = [null, 0, 3000];
  const previousRouteIds: Array<number | null> = [null, 1, 7];

  test("every bus edge cost is > 0 and transfer component >= 0 for all profiles and feedback extremes", () => {
    const failures: string[] = [];
    let checked = 0;

    for (const profile of profiles) {
      const config = makeConfig(profile.weights);
      for (const speed of speedScores) {
        for (const crowd of crowdScores) {
          for (const availabilityRatio of availabilities) {
            for (const effectivePrice of prices) {
              const metrics: RouteMetricsById = new Map([[1, makeMetric({
                effectiveSpeedScore: speed,
                effectiveCrowdingScore: crowd,
                effectivePrice,
                availabilityRatio,
              })]]);

              for (const previousRouteId of previousRouteIds) {
                for (let accumulated = 0; accumulated <= 5; accumulated += 1) {
                  const step = buildBusEdge(busEdge, previousRouteId, accumulated, metrics, config);
                  checked += 1;
                  if (!(step.cost > 0) || step.components.transfer < 0) {
                    failures.push(`${profile.id} w=${JSON.stringify(profile.weights)} speed=${speed} crowd=${crowd} avail=${availabilityRatio} price=${effectivePrice} prev=${previousRouteId} k=${accumulated} cost=${step.cost} transfer=${step.components.transfer}`);
                  }
                }
              }
            }
          }
        }
      }
    }

    expect(checked).toBeGreaterThan(100_000);
    expect(failures.slice(0, 5)).toEqual([]);
  });

  test("every walking edge cost is > 0, including zero-length walks", () => {
    for (const profile of profiles) {
      const config = makeConfig(profile.weights);
      for (const distanceM of [0, 1, 50, 400, 1000, 2000]) {
        expect(buildWalkingEdge(1, 2, distanceM, config).cost).toBeGreaterThan(0);
      }
    }
  });

  test("a zero-valued edge is floored at MIN_EDGE_COST", () => {
    const zero = { speed: 0, crowding: 0, price: 0, transfer: 0, walking: 0, availability: 0 };
    expect(computeCost(zero, UNIFORM_WEIGHTS)).toBe(MIN_EDGE_COST);
  });

  test("a non-finite edge cost fails loudly instead of corrupting the heap", () => {
    const parts = { speed: Number.NaN, crowding: 0, price: 0, transfer: 0, walking: 0, availability: 0 };
    expect(() => computeCost(parts, UNIFORM_WEIGHTS)).toThrow(/not finite/);
  });
});

// Mirrors research/negative_cost_repro.mjs, run in-process instead of through a worker thread.
describe("A* search on toy graphs", () => {
  let fetchSpy: jest.SpyInstance;

  beforeEach(() => {
    // Bus geometry enrichment calls OSRM; force its offline fallback.
    fetchSpy = jest.spyOn(globalThis, "fetch").mockRejectedValue(new Error("offline in tests"));
  });

  afterEach(() => {
    fetchSpy.mockRestore();
  });

  const NODE_SPACING_DEG = 0.0033; // ~300 m at Damascus latitude

  function buildChainGraph(routeIdForHop: (hopIndex: number) => number, nodeCount: number): RoutingGraphSnapshot {
    const nodes = Array.from({ length: nodeCount }, (_, i) => ({
      id: i + 1,
      latitude: 33.5,
      longitude: 36.28 + i * NODE_SPACING_DEG,
    }));
    const routeIds = new Set<number>();
    const edges: RoutingGraphEdge[] = [];
    let id = 1;
    for (let i = 1; i < nodeCount; i += 1) {
      const routeId = routeIdForHop(i - 1);
      routeIds.add(routeId);
      for (const [a, b] of [[i, i + 1], [i + 1, i]] as const) {
        edges.push({ id: id++, from_node: a, to_node: b, route_id: routeId, travel_time: 45, distance_km: 0.3, geom: null });
      }
    }
    return {
      routes: [...routeIds].map((routeId) => ({
        id: routeId,
        name: `toy-${routeId}`,
        type: "bus",
        avg_speed_kmh: 25,
        base_price: 3000,
        frequency_minutes: null,
        crowding_tendency: "medium",
      })),
      nodes,
      edges,
      routeNodes: edges
        .filter((edge) => edge.from_node < edge.to_node)
        .flatMap((edge) => [
          { route_id: edge.route_id as number, node_id: edge.from_node, sequence_order: 0 },
          { route_id: edge.route_id as number, node_id: edge.to_node, sequence_order: 1 },
        ]),
      loadedAt: "t",
      graphVersion: "toy",
    };
  }

  const reproGraph = buildChainGraph(() => 1, 5);
  const reproConfig = {
    maxWalkingDistanceM: 400,
    maxTotalWalkingDistanceM: 1000,
    maxWalkingNeighbors: 12,
    maxBusTransfers: 5,
    walkingSpeedMps: 1.25,
    walkLinearCoeff: backConstants.WALK_LINEAR_COEFF,
    walkExpCoeff: backConstants.WALK_EXP_COEFF,
    walkExpScaleM: backConstants.WALK_EXP_SCALE_M,
    transferExpCoeff: TRANSFER_EXP_COEFF,
    transferExpRate: TRANSFER_EXP_RATE,
  };
  // Same arithmetic as buildAlternativeProfiles() "fewer_transfers".
  const fewerTransfers = normalizeWeights({
    ...UNIFORM_WEIGHTS,
    transfer: 0.2 * 5,
    walking: 0.2 * 1.1,
    speed: 0.2 * 0.85,
  });
  const noFeedback = [makeMetric()];
  const fastAndEmpty = [makeMetric({ effectiveSpeedScore: 5, effectiveCrowdingScore: 1 })];

  const scenarios: Array<[string, RoutingPreferenceWeights, RouteLiveMetricForRouting[]]> = [
    ["balanced profile, no feedback", UNIFORM_WEIGHTS, noFeedback],
    ["'Fewer Transfers' profile, no feedback", fewerTransfers, noFeedback],
    ["balanced profile, route rated fast + empty", UNIFORM_WEIGHTS, fastAndEmpty],
  ];

  test.each(scenarios)("%s returns a route", async (_label, weights, routeMetrics) => {
    const payload: RoutingWorkerPayload = {
      graph: reproGraph,
      routeMetrics,
      walkingMode: "dynamic",
      from: { lat: 33.5, lng: 36.2799 },
      to: { lat: 33.5, lng: 36.2933 },
      config: { ...reproConfig, weights },
    };

    const result = await runWeightedAStar(payload);

    expect(result.segments.map((segment) => segment.mode)).toEqual(["walk", "bus", "walk"]);
    expect(result.transferCount).toBe(0);
    expect(result.components.transfer).toBe(0);
    expect(result.totalCost).toBeGreaterThan(0);
    for (const segment of result.segments) {
      expect(segment.cost).toBeGreaterThan(0);
    }
  });

  test("a forced 3-transfer chain charges exactly the third transfer's penalty", async () => {
    // Four routes, one hop each; walks between stops (~300 m) exceed the 200 m cap,
    // so the only path rides all four and makes 3 bus-to-bus transfers.
    const graph = buildChainGraph((hop) => hop + 1, 5);
    const payload: RoutingWorkerPayload = {
      graph,
      routeMetrics: [1, 2, 3, 4].map((routeId) => makeMetric({ routeId })),
      walkingMode: "dynamic",
      from: { lat: 33.5, lng: 36.2799 },
      to: { lat: 33.5, lng: 36.28 + 4 * NODE_SPACING_DEG + 0.0001 },
      config: { ...reproConfig, maxWalkingDistanceM: 200, weights: fewerTransfers },
    };

    const result = await runWeightedAStar(payload);

    expect(result.transferCount).toBe(3);
    expect(result.components.transfer).toBeCloseTo(cumulativeTransferPenalty(3), 12);
    expect(result.segments.filter((segment) => segment.mode === "bus").map((segment) => segment.routeId))
      .toEqual([1, 2, 3, 4]);
  });
});

import type { FastifyInstance } from "fastify";
import { GraphCacheService, type GraphSnapshot } from "../graphCache";

function snapshot(graphVersion: string, nodeCount = 1): GraphSnapshot {
  return {
    routes: [],
    nodes: Array.from({ length: nodeCount }, (_, index) => ({ id: index + 1, latitude: 33.5, longitude: 36.3 })),
    edges: [],
    routeNodes: [],
    loadedAt: new Date().toISOString(),
    graphVersion,
  };
}

function deferred<T = void>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const fastify = {
  log: { info: jest.fn(), warn: jest.fn(), error: jest.fn() },
} as unknown as FastifyInstance;

describe("GraphCacheService", () => {
  test("keeps serving the old snapshot while a rebuild runs, then swaps", async () => {
    let dbVersion = "v1";
    const build = deferred();
    const cache = new GraphCacheService({
      loadSnapshot: async () => snapshot(dbVersion, dbVersion === "v1" ? 10 : 12),
      runBuild: () => build.promise,
    });

    await cache.warmup(fastify);
    const rebuilt = cache.rebuild(fastify, true);

    const during = await cache.getSnapshot(fastify);
    expect(during.graphVersion).toBe("v1");
    expect(during.nodes).toHaveLength(10);
    expect(cache.getStatus().rebuild.isRebuilding).toBe(true);

    dbVersion = "v2"; // the builder's swap transaction committed
    build.resolve();
    await rebuilt;

    expect((await cache.getSnapshot(fastify)).graphVersion).toBe("v2");
    expect(cache.getStatus().rebuild).toMatchObject({ isRebuilding: false, lastError: null });
  });

  test("serves the old snapshot during the post-swap reload", async () => {
    const reload = deferred<GraphSnapshot>();
    let loads = 0;
    const cache = new GraphCacheService({
      loadSnapshot: () => (++loads === 1 ? Promise.resolve(snapshot("v1")) : reload.promise),
      runBuild: async () => undefined,
    });

    await cache.warmup(fastify);
    const rebuilt = cache.rebuild(fastify, true);
    await new Promise((resolve) => setImmediate(resolve)); // let the build finish and the reload start

    expect(loads).toBe(2);
    expect((await cache.getSnapshot(fastify)).graphVersion).toBe("v1");

    reload.resolve(snapshot("v2"));
    await rebuilt;
    expect((await cache.getSnapshot(fastify)).graphVersion).toBe("v2");
  });

  test("a failed background build keeps the old snapshot and records lastError", async () => {
    const unhandled = jest.fn();
    process.on("unhandledRejection", unhandled);
    const cache = new GraphCacheService({
      loadSnapshot: async () => snapshot("v1"),
      runBuild: async () => {
        throw new Error("No LineString placemarks found");
      },
    });

    try {
      await cache.warmup(fastify);
      expect(await cache.rebuild(fastify, false)).toBeNull();
      await new Promise((resolve) => setTimeout(resolve, 10));

      expect(unhandled).not.toHaveBeenCalled();
      expect(cache.getStatus().rebuild).toMatchObject({
        isRebuilding: false,
        lastError: "No LineString placemarks found",
      });
      expect((await cache.getSnapshot(fastify)).graphVersion).toBe("v1");
    } finally {
      process.off("unhandledRejection", unhandled);
    }
  });

  test("a failed post-swap reload keeps the old snapshot and retries on the next read", async () => {
    let loads = 0;
    const cache = new GraphCacheService({
      loadSnapshot: async () => {
        loads += 1;
        if (loads === 2) {
          throw new Error("connection reset");
        }
        return snapshot(`v${loads}`);
      },
      runBuild: async () => undefined,
    });

    await cache.warmup(fastify);
    await expect(cache.rebuild(fastify, true)).rejects.toThrow(/reloading it failed: connection reset/);
    expect(cache.getStatus()).toMatchObject({ isStale: true, graphVersion: "v1" });

    expect((await cache.getSnapshot(fastify)).graphVersion).toBe("v3");
    expect(cache.getStatus().isStale).toBe(false);
  });

  test("invalidate() makes the next read wait for a load started after it", async () => {
    const early = deferred<GraphSnapshot>();
    let loads = 0;
    const cache = new GraphCacheService({
      loadSnapshot: () => {
        loads += 1;
        if (loads === 1) return Promise.resolve(snapshot("v1"));
        if (loads === 2) return early.promise; // started before the admin write committed
        return Promise.resolve(snapshot("v3"));
      },
      runBuild: async () => undefined,
    });

    await cache.warmup(fastify);
    cache.invalidate();
    const first = cache.getSnapshot(fastify); // load #2
    cache.invalidate(); // another write lands while #2 is in flight
    const second = cache.getSnapshot(fastify); // must not reuse #2

    early.resolve(snapshot("v2"));
    expect((await second).graphVersion).toBe("v3");
    // #2 finishing after #3 must not roll the snapshot back.
    await first;
    expect((await cache.getSnapshot(fastify)).graphVersion).toBe("v3");
  });

  test("a failed reload after invalidate() falls back to the previous snapshot", async () => {
    let loads = 0;
    const cache = new GraphCacheService({
      loadSnapshot: async () => {
        loads += 1;
        if (loads === 2) {
          throw new Error("db down");
        }
        return snapshot(`v${loads}`);
      },
      runBuild: async () => undefined,
    });

    await cache.warmup(fastify);
    cache.invalidate();
    expect((await cache.getSnapshot(fastify)).graphVersion).toBe("v1");
    expect(cache.getStatus().lastLoadError).toBe("db down");
  });
});

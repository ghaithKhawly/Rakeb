import type { FastifyInstance } from "fastify";
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";

// Serialises graph writers. script/build_graph_from_kmz.py holds it for a whole rebuild;
// admin route create/delete take it per transaction. Keep in sync with GRAPH_WRITE_LOCK_KEY there.
export const GRAPH_WRITE_LOCK_KEY = 815200001;

type PgClient = Awaited<ReturnType<FastifyInstance["pg"]["connect"]>>;

type RouteRow = {
  id: number;
  name: string;
  type: string;
  avg_speed_kmh: number | null;
  base_price: number | null;
  frequency_minutes: number | null;
  crowding_tendency: string | null;
};

type NodeRow = {
  id: number;
  latitude: number;
  longitude: number;
};

type EdgeRow = {
  id: number;
  from_node: number;
  to_node: number;
  route_id: number | null;
  travel_time: number;
  distance_km: number;
  geom: string | null;
};

type RouteNodeRow = {
  route_id: number;
  node_id: number;
  sequence_order: number;
};

export type GraphSnapshot = {
  routes: RouteRow[];
  nodes: NodeRow[];
  edges: EdgeRow[];
  routeNodes: RouteNodeRow[];
  loadedAt: string | null;
  graphVersion: string | null;
};

type RebuildStatus = {
  isRebuilding: boolean;
  startedAt: string | null;
  finishedAt: string | null;
  lastError: string | null;
};

type GraphCacheDeps = {
  loadSnapshot?: (fastify: FastifyInstance) => Promise<GraphSnapshot>;
  runBuild?: (fastify: FastifyInstance) => Promise<void>;
};

type InflightLoad = { seq: number; promise: Promise<GraphSnapshot> };

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/**
 * Takes the graph write lock for the current transaction. Returns false while a rebuild
 * is running, so admin writes can answer 409 instead of racing the swap.
 */
export async function tryLockGraphWrites(client: PgClient): Promise<boolean> {
  const result = await client.query(
    "SELECT pg_try_advisory_xact_lock($1) AS locked",
    [GRAPH_WRITE_LOCK_KEY],
  );
  return (result.rows[0] as { locked?: boolean } | undefined)?.locked === true;
}

/**
 * In-memory routing graph.
 *
 * - A snapshot, once loaded, is only ever replaced by a newer successful load; it is never
 *   cleared. If a load fails, readers keep getting the previous snapshot.
 * - rebuild(): the builder script stages the new graph and swaps it in one DB transaction.
 *   Readers keep the old snapshot during the build and the reload after it.
 * - invalidate(): for direct DB writes (admin route create/delete). The next read waits for
 *   a load that started after the invalidation.
 */
export class GraphCacheService {
  private snapshot: GraphSnapshot | null = null;
  private loadSeq = 0;
  private appliedSeq = 0;
  private staleBeforeSeq = 0;
  private inflight: InflightLoad | null = null;
  private rebuildPromise: Promise<GraphSnapshot> | null = null;
  private lastInvalidatedAt: string | null = null;
  private lastLoadError: string | null = null;
  private rebuildStatus: RebuildStatus = {
    isRebuilding: false,
    startedAt: null,
    finishedAt: null,
    lastError: null,
  };
  private readonly loadSnapshot: (fastify: FastifyInstance) => Promise<GraphSnapshot>;
  private readonly runBuild: (fastify: FastifyInstance) => Promise<void>;

  constructor(deps: GraphCacheDeps = {}) {
    this.loadSnapshot = deps.loadSnapshot ?? loadSnapshotFromDb;
    this.runBuild = deps.runBuild ?? runBuildScript;
  }

  async warmup(fastify: FastifyInstance): Promise<GraphSnapshot> {
    return this.getSnapshot(fastify, false);
  }

  invalidate(): void {
    this.staleBeforeSeq = this.loadSeq;
    this.lastInvalidatedAt = new Date().toISOString();
  }

  /**
   * Runs the KMZ builder, then reloads. On failure the current snapshot stays and the error
   * is recorded in getStatus().rebuild.lastError. Without waitForCompletion the failure is
   * only recorded, never thrown.
   */
  async rebuild(
    fastify: FastifyInstance,
    waitForCompletion = false,
  ): Promise<GraphSnapshot | null> {
    if (!this.rebuildPromise) {
      this.rebuildStatus = {
        isRebuilding: true,
        startedAt: new Date().toISOString(),
        finishedAt: null,
        lastError: null,
      };
      const promise = this.runRebuild(fastify);
      this.rebuildPromise = promise;
      promise.then(
        () => { this.rebuildPromise = null; },
        () => { this.rebuildPromise = null; },
      );
    }

    if (waitForCompletion) {
      return this.rebuildPromise;
    }

    return null;
  }

  async getSnapshot(fastify: FastifyInstance, forceRefresh = false): Promise<GraphSnapshot> {
    if (forceRefresh) {
      this.invalidate();
    }

    if (this.snapshot && this.appliedSeq > this.staleBeforeSeq) {
      return this.snapshot;
    }

    const load = this.inflight && this.inflight.seq > this.staleBeforeSeq
      ? this.inflight
      : this.startLoad(fastify);

    try {
      return await load.promise;
    } catch (error) {
      if (this.snapshot) {
        fastify.log.error({ err: error }, "Graph reload failed; serving the previous snapshot");
        return this.snapshot;
      }
      throw error;
    }
  }

  getStatus() {
    return {
      isLoaded: this.snapshot !== null,
      isStale: this.snapshot !== null && this.appliedSeq <= this.staleBeforeSeq,
      loadedAt: this.snapshot?.loadedAt ?? null,
      graphVersion: this.snapshot?.graphVersion ?? null,
      lastInvalidatedAt: this.lastInvalidatedAt,
      lastLoadError: this.lastLoadError,
      rebuild: this.rebuildStatus,
      counts: this.snapshot
        ? {
            routes: this.snapshot.routes.length,
            nodes: this.snapshot.nodes.length,
            edges: this.snapshot.edges.length,
            routeNodes: this.snapshot.routeNodes.length,
          }
        : null,
    };
  }

  private startLoad(fastify: FastifyInstance): InflightLoad {
    const seq = ++this.loadSeq;
    const promise = this.loadSnapshot(fastify).then(
      (loaded) => {
        // An older load finishing late must not overwrite a newer one.
        if (seq > this.appliedSeq) {
          this.snapshot = loaded;
          this.appliedSeq = seq;
          this.lastLoadError = null;
        }
        return this.snapshot ?? loaded;
      },
      (error: unknown) => {
        this.lastLoadError = errorMessage(error);
        throw error;
      },
    );
    const entry: InflightLoad = { seq, promise };
    this.inflight = entry;
    const clear = () => {
      if (this.inflight === entry) {
        this.inflight = null;
      }
    };
    promise.then(clear, clear);
    return entry;
  }

  private async runRebuild(fastify: FastifyInstance): Promise<GraphSnapshot> {
    const finish = (lastError: string | null) => {
      this.rebuildStatus = {
        ...this.rebuildStatus,
        isRebuilding: false,
        finishedAt: new Date().toISOString(),
        lastError,
      };
    };

    try {
      // The live graph is untouched until the script's swap transaction commits.
      await this.runBuild(fastify);
    } catch (error) {
      finish(errorMessage(error));
      fastify.log.error({ err: error }, "Graph rebuild failed; still serving the previous graph");
      throw error;
    }

    try {
      // Not invalidate(): readers keep the old snapshot until this load lands.
      const snapshot = await this.startLoad(fastify).promise;
      finish(null);
      return snapshot;
    } catch (error) {
      // The DB already holds the new graph, so the next read should retry the load.
      this.invalidate();
      const message = `Graph rebuilt in the database, but reloading it failed: ${errorMessage(error)}`;
      finish(message);
      fastify.log.error({ err: error }, message);
      throw new Error(message);
    }
  }
}

async function runBuildScript(fastify: FastifyInstance): Promise<void> {
  const scriptPath = process.env.GRAPH_REBUILD_SCRIPT_PATH
    ?? path.resolve(process.cwd(), "../script/build_graph_from_kmz.py");

  const kmzPaths = (process.env.GRAPH_KMZ_FILES
    ?? path.resolve(process.cwd(), "../script/busses.kmz"))
    .split(",")
    .map((entry) => entry.trim())
    .filter((entry) => entry.length > 0);

  if (!existsSync(scriptPath)) {
    throw new Error(`Graph rebuild script not found at: ${scriptPath}`);
  }

  if (kmzPaths.length === 0) {
    throw new Error("GRAPH_KMZ_FILES is empty. Provide at least one KMZ path.");
  }

  if (!process.env.DATABASE_URL) {
    throw new Error("DATABASE_URL is required for graph rebuild.");
  }

  const pythonExec = process.env.PYTHON_EXECUTABLE ?? "python";

  // DATABASE_URL reaches the script through the inherited environment, not argv,
  // so the password never shows up in the process list.
  await new Promise<void>((resolve, reject) => {
    const child = spawn(pythonExec, [scriptPath, ...kmzPaths], {
      stdio: ["ignore", "pipe", "pipe"],
      env: process.env,
    });

    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => {
      stdout += chunk.toString();
    });
    child.stderr.on("data", (chunk) => {
      stderr += chunk.toString();
    });

    child.on("error", (error) => {
      reject(error);
    });

    child.on("close", (code) => {
      if (code === 0) {
        fastify.log.info({ output: stdout.trim() }, "Graph build script finished");
        resolve();
        return;
      }

      reject(new Error(`Graph build script failed with code ${code}. ${stderr.trim()}`));
    });
  });
}

/**
 * graphVersion = "<KMZ sha256, first 16 hex>.<route set fingerprint, first 12 hex>".
 * The KMZ hash comes from the latest graph_builds row ("nobuild" before the first build).
 * The fingerprint covers active route ids plus the geometry of non-KMZ routes, so creating or
 * deleting an admin route also changes the version and stops cached history from being reused.
 */
async function loadSnapshotFromDb(fastify: FastifyInstance): Promise<GraphSnapshot> {
  const client = await fastify.pg.connect();

  try {
    // One snapshot for all reads, so a concurrent swap can't mix old and new rows.
    await client.query("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY");

    const routesResult = await client.query<RouteRow>(
      `SELECT id, name, type, avg_speed_kmh, base_price, frequency_minutes, crowding_tendency
       FROM routes
       WHERE type IN ('bus', 'microbus') AND retired_at IS NULL
       ORDER BY id`,
    );
    const nodesResult = await client.query<NodeRow>(
      "SELECT id, latitude, longitude FROM nodes ORDER BY id",
    );
    const edgesResult = await client.query<EdgeRow>(
      "SELECT id, from_node, to_node, route_id, travel_time, distance_km, ST_AsGeoJSON(geom) AS geom FROM edges ORDER BY id",
    );
    const routeNodesResult = await client.query<RouteNodeRow>(
      "SELECT route_id, node_id, sequence_order FROM route_nodes ORDER BY route_id, sequence_order",
    );
    const versionResult = await client.query<{ kmz_sha256: string | null; route_fingerprint: string }>(
      `SELECT
         (SELECT kmz_sha256 FROM graph_builds ORDER BY id DESC LIMIT 1) AS kmz_sha256,
         md5(COALESCE(string_agg(
           id::text || ':' || CASE WHEN source = 'kmz' THEN 'kmz' ELSE COALESCE(md5(ST_AsBinary(geom)), '') END,
           ',' ORDER BY id
         ), '')) AS route_fingerprint
       FROM routes
       WHERE type IN ('bus', 'microbus') AND retired_at IS NULL`,
    );

    await client.query("COMMIT");

    const version = versionResult.rows[0];
    const kmzPart = version?.kmz_sha256?.slice(0, 16) ?? "nobuild";
    const graphVersion = `${kmzPart}.${(version?.route_fingerprint ?? "").slice(0, 12)}`;

    return {
      routes: routesResult.rows,
      nodes: nodesResult.rows,
      edges: edgesResult.rows,
      routeNodes: routeNodesResult.rows,
      loadedAt: new Date().toISOString(),
      graphVersion,
    };
  } catch (error) {
    await client.query("ROLLBACK").catch(() => undefined);
    throw error;
  } finally {
    client.release();
  }
}

export const graphCache = new GraphCacheService();

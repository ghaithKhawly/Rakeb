// Runs the KMZ graph builder once against DATABASE_URL and fails (exit 1) if the rebuild
// deleted or changed any row that references routes, or moved/deleted any route id.
//
//   npm run verify:rebuild            # check existing data
//   npm run verify:rebuild -- --seed  # also add one feedback/metrics/session/history row
//                                     # first (removed again afterwards)
//
// Uses the same env as the API rebuild: PYTHON_EXECUTABLE, GRAPH_REBUILD_SCRIPT_PATH,
// GRAPH_KMZ_FILES. Run it on a quiet database: concurrent app writes show up as changes.
import "dotenv/config";
import { spawn } from "node:child_process";
import path from "node:path";
import pkg from "pg";

const { Client } = pkg;

// Tables that reference routes and must survive a rebuild untouched.
// route_driver_availability may gain rows for new KMZ routes; existing rows must not change.
const PROTECTED_TABLES = [
  { table: "bus_feedback_reports", key: "id", allowNewRows: false },
  { table: "route_live_metrics", key: "route_id", allowNewRows: false },
  { table: "route_driver_availability", key: "route_id", allowNewRows: true },
  { table: "driver_sessions", key: "id", allowNewRows: false },
  { table: "travel_history", key: "id", allowNewRows: false },
];

async function rowDigests(client, { table, key }) {
  const res = await client.query(`SELECT ${key}::text AS key, md5(t::text) AS digest FROM ${table} t`);
  return new Map(res.rows.map((row) => [row.key, row.digest]));
}

async function snapshot(client) {
  const tables = {};
  for (const spec of PROTECTED_TABLES) {
    tables[spec.table] = await rowDigests(client, spec);
  }
  const routes = await client.query(
    "SELECT id, name, source, source_key, retired_at IS NOT NULL AS retired FROM routes ORDER BY id",
  );
  const danglingHistory = await client.query(`
    SELECT COUNT(*)::int AS count
    FROM travel_history th, unnest(th.route_ids) AS rid
    WHERE NOT EXISTS (SELECT 1 FROM routes r WHERE r.id = rid)
  `);
  const graph = await client.query(`
    SELECT (SELECT COUNT(*) FROM nodes)::int AS nodes,
           (SELECT COUNT(*) FROM edges)::int AS edges,
           (SELECT COUNT(*) FROM graph_builds)::int AS builds
  `);
  return {
    tables,
    routes: new Map(routes.rows.map((row) => [row.id, row])),
    danglingHistory: danglingHistory.rows[0].count,
    graph: graph.rows[0],
  };
}

async function seed(client) {
  const route = await client.query(
    "SELECT id FROM routes WHERE type IN ('bus', 'microbus') AND retired_at IS NULL ORDER BY id LIMIT 1",
  );
  if (route.rows.length === 0) {
    throw new Error("--seed needs at least one active route; run the builder once first.");
  }
  const routeId = route.rows[0].id;
  const user = await client.query(
    "INSERT INTO users (username, password_hash, role) VALUES ($1, 'x', 'driver') RETURNING id",
    [`rebuild-check-${Date.now()}`],
  );
  const userId = user.rows[0].id;

  await client.query(
    "INSERT INTO bus_feedback_reports (route_id, user_id, crowding_level, comment) VALUES ($1, $2, 3, 'rebuild check')",
    [routeId, userId],
  );
  await client.query(
    "INSERT INTO driver_sessions (user_id, route_id, checked_out_at) VALUES ($1, $2, NOW())",
    [userId, routeId],
  );
  await client.query(
    `INSERT INTO travel_history (user_id, origin_lat, origin_lng, dest_lat, dest_lng, route_ids, day_of_week, hour_of_day)
     VALUES ($1, 33.51, 36.29, 33.52, 36.30, ARRAY[$2::int], 1, 8)`,
    [userId, routeId],
  );
  const metrics = await client.query(
    "INSERT INTO route_live_metrics (route_id, reports_count) VALUES ($1, 1) ON CONFLICT (route_id) DO NOTHING RETURNING route_id",
    [routeId],
  );
  console.log(`Seeded rows for route ${routeId} (user ${userId}).`);
  return { userId, metricsRouteId: metrics.rows[0]?.route_id ?? null };
}

async function unseed(client, seeded) {
  // users -> feedback, driver_sessions, travel_history cascade on delete.
  await client.query("DELETE FROM users WHERE id = $1", [seeded.userId]);
  if (seeded.metricsRouteId != null) {
    await client.query("DELETE FROM route_live_metrics WHERE route_id = $1", [seeded.metricsRouteId]);
  }
  console.log("Removed seeded rows.");
}

function runBuilder() {
  const scriptPath = process.env.GRAPH_REBUILD_SCRIPT_PATH
    ?? path.resolve(process.cwd(), "../script/build_graph_from_kmz.py");
  const kmzPaths = (process.env.GRAPH_KMZ_FILES ?? path.resolve(process.cwd(), "../script/busses.kmz"))
    .split(",")
    .map((entry) => entry.trim())
    .filter(Boolean);
  const pythonExec = process.env.PYTHON_EXECUTABLE ?? "python";

  return new Promise((resolve, reject) => {
    const child = spawn(pythonExec, [scriptPath, ...kmzPaths], { stdio: "inherit", env: process.env });
    child.on("error", reject);
    child.on("close", (code) => (code === 0 ? resolve() : reject(new Error(`builder exited with code ${code}`))));
  });
}

function compare(before, after) {
  const checks = [];
  const check = (name, ok, detail) => checks.push({ name, ok, detail });

  for (const spec of PROTECTED_TABLES) {
    const b = before.tables[spec.table];
    const a = after.tables[spec.table];
    const missing = [...b.keys()].filter((key) => !a.has(key));
    const changed = [...b.keys()].filter((key) => a.has(key) && a.get(key) !== b.get(key));
    const added = [...a.keys()].filter((key) => !b.has(key));
    const ok = missing.length === 0 && changed.length === 0 && (spec.allowNewRows || added.length === 0);
    check(
      `${spec.table} rows`,
      ok,
      `${b.size} -> ${a.size}` + (missing.length ? `, deleted ${missing.join(",")}` : "")
        + (changed.length ? `, changed ${changed.join(",")}` : "")
        + (added.length ? `, added ${added.length}` : ""),
    );
  }

  const lostRoutes = [...before.routes.keys()].filter((id) => !after.routes.has(id));
  check("no route deleted", lostRoutes.length === 0, lostRoutes.length ? `deleted ids ${lostRoutes.join(",")}` : `${before.routes.size} routes kept`);

  const movedKeys = [...before.routes.values()].filter((route) => {
    const next = after.routes.get(route.id);
    return next && route.source_key != null && next.source_key !== route.source_key;
  });
  check("route ids keep their source_key", movedKeys.length === 0, movedKeys.map((r) => r.id).join(",") || "ok");

  const lostAdmin = [...before.routes.values()].filter((route) => {
    const next = after.routes.get(route.id);
    return route.source === "admin" && !route.retired && (!next || next.retired || next.source !== "admin");
  });
  check("admin routes kept active", lostAdmin.length === 0, lostAdmin.map((r) => r.id).join(",") || "ok");

  check(
    "travel_history.route_ids still resolve",
    after.danglingHistory <= before.danglingHistory,
    `${before.danglingHistory} -> ${after.danglingHistory} dangling ids`,
  );
  check("graph non-empty", after.graph.nodes > 0 && after.graph.edges > 0, `nodes ${after.graph.nodes}, edges ${after.graph.edges}`);
  check("build recorded", after.graph.builds === before.graph.builds + 1, `graph_builds ${before.graph.builds} -> ${after.graph.builds}`);

  return checks;
}

async function main() {
  const client = new Client({ connectionString: process.env.DATABASE_URL });
  await client.connect();
  let seeded = null;

  try {
    if (process.argv.includes("--seed")) {
      seeded = await seed(client);
    }

    const before = await snapshot(client);
    await runBuilder();
    const after = await snapshot(client);
    const checks = compare(before, after);

    for (const { name, ok, detail } of checks) {
      console.log(`${ok ? "PASS" : "FAIL"}  ${name.padEnd(40)} ${detail}`);
    }
    if (checks.some((c) => !c.ok)) {
      process.exitCode = 1;
    }
  } finally {
    if (seeded) {
      await unseed(client, seeded);
    }
    await client.end();
  }
}

main().catch((error) => {
  console.error("verify-rebuild-error:", error.message || error);
  process.exit(1);
});

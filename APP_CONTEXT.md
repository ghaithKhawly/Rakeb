# JR App Context (Single Source of Truth)

Last updated: 2026-12-11
Scope: Product + architecture + routing decisions for backend, graph pipeline, and client/server routing behavior.

## 1) Product Scope
- Region: Damascus, Syria.
- Transit focus: bus network only (about 45 buses/routes expected).
- Source of truth for transit geometry: KMZ.
- Users: single routing behavior model (no user segmentation by role/type for routing logic).
- Routing objective: user-preference-driven (not one fixed global objective).

## 2) Current Architecture (Observed)
- Backend: Fastify + TypeScript + PostgreSQL/PostGIS.
- Graph cache: in-memory snapshot service with invalidate/rebuild flow.
- Routing execution: worker thread (Node worker_threads) via routing worker client.
- Graph build pipeline: Python script upserts KMZ routes by stable key, builds nodes/edges/route_nodes into staging tables, and swaps them in with one transaction.
- Frontend: routing UI scaffold exists, but full end-to-end client-side routing integration is not fully wired yet.

## 3) Canonical Graph Builder
- Preferred builder (current decision): KMZ builder (`script/build_graph_from_kmz.py`).
- Rebuild policy: mandatory when KMZ changes.
- Route identity: `routes.source_key` (`kmz:<placemark name>`, `#2`, `#3` for repeated names). Route ids never change across rebuilds.
  - Placemarks match existing routes by name; repeated names pair by geometric closeness (Hausdorff), not document order.
  - Renaming a placemark = retire the old route + insert a new one (new id). Geometry edits keep the id.
  - KMZ routes missing from the KMZ are retired (`routes.retired_at`), never deleted. They leave the routing graph and the bus list, and stop accepting feedback and driver check-ins; their feedback/metrics/availability/sessions stay. Reappearing in the KMZ reactivates the same id.
  - A KMZ with zero LineString placemarks aborts the build (no mass retire).
  - Deleting a KMZ route from the admin dashboard is undone by the next rebuild (re-inserted with a new id; its feedback was cascade-deleted with it). Remove it from the KMZ instead.
- Admin-drawn routes (`routes.source = 'admin'`): preserved across rebuilds and fed into the build, so they get transfer nodes with KMZ routes. Between creation and the next rebuild they are routable on their own nodes (walking transfers only). They are not written back to the KMZ.
- Never touched by a rebuild: `bus_feedback_reports`, `route_live_metrics`, `route_driver_availability` (only gains rows for new routes), `driver_sessions`, `travel_history`.
- New KMZ routes get `base_price = 3000`, `crowding_tendency = 'medium'`, `avg_speed_kmh = 25`. Existing routes keep admin-edited values (a NULL price is filled with 3000).

## 4) Routing Strategy (Decided)
- Default mode: client-side routing.
- Fallback mode: server-side routing.
- Fallback trigger: automatic if client-side routing fails.
- Routing logic parity: client and server should use the same logic if implementation cost/performance is acceptable.

## 5) Graph Delivery to Client
- Delivery model: full graph payload (not reduced/minified only).
- Target payload size: around 10 MB.
- Refresh cadence: daily.

## 6) Walking + Transfer Model (Decided)
- Walking edge generation: dynamic during A* expansion.
- Hybrid stance: dynamic is primary; precomputed walking fallback is allowed if dynamic routing fails.
- User preference includes hard walking caps:
  - per-leg cap: `maxWalkingDistanceM`
  - trip-level cumulative cap: `maxTotalWalkingDistanceM`
- Transfer penalty behavior:
  - Bus transfer penalty: first 2 transfers free, then exponential penalty from transfer #3 onward (bus-to-bus route switch only).
  - Walking penalty: exp+linear model from first walking segment.
  - Severity target: mild (soft exponential growth).

## 7) Graph Rebuild/Cache Behavior (Decided)
- Rebuild trigger owner: deployment pipeline (or admin `POST /api/busses/graph/invalidate?rebuild=true`).
- During rebuild: serve requests from old graph (no hard outage for routing requests).
  - DB: the builder writes TEMP staging tables, then one transaction upserts routes, replaces nodes/route_nodes/edges and records `graph_builds`. Readers see the old graph until COMMIT; a failed build leaves the live tables untouched.
  - Memory: the API keeps the current snapshot through the build and the reload after it, and replaces it only when the reload succeeds. On failure the old snapshot stays and the error is in `GET /graph/cache` → `rebuild.lastError`.
  - Snapshot loads read all tables in one REPEATABLE READ transaction, so a load never mixes pre- and post-swap rows.
  - Admin route create/delete call `invalidate()`: the next read waits for a fresh load and falls back to the old snapshot if that load fails.
- Concurrency: Postgres advisory lock `815200001` serialises graph writers. The builder holds it for the whole run (waits up to 60 s for it); admin route create/delete answer 409 while it is held.
- History reuse rule:
  - Reuse old result only while graph is unchanged.
  - Recompute route if graph version changed.
- Graph change detection key: KMZ file hash.
  - `graphVersion = <sha256 of the KMZ bytes, 16 hex>.<route-set fingerprint, 12 hex>`; the KMZ hash comes from the latest `graph_builds` row (`nobuild` before the first build).
  - The fingerprint covers active route ids plus the geometry of non-KMZ routes. Same KMZ + same routes = same version, so a no-op rebuild keeps history reusable; an admin route create/delete changes it, so a deleted route is never served from cached history.

## 8) Directionality + Correctness Priorities
- Direction assumption for now: one-way.
- Not acceptable risk: wrong transfer choices.
- High-priority risks to continuously guard against:
  - route unavailable but still suggested
  - stale graph after KMZ change
  - cost weighting not matching user intent

## 9) History Policy (Current)
- Retention intent: keep history until graph changes, plus auto-expiry.
- Auto-expiry window: 90 days.

## 10) Security Direction
- Sensitive graph/bus mutation endpoints should be admin-protected.
- Current implementation still needs full RBAC hardening.

## 11) Open Decision (Needs Product Confirmation)
- Behavior when no safe/valid route exists:
  - Option A: strict no-route response
  - Option B: return best-effort route with uncertainty label
- Decision pending for partial-route fallback return policy.

## 12) Update Protocol (How This File Will Be Maintained)
This file must be updated whenever a meaningful change happens in:
- routing algorithm/cost model
- graph build/rebuild/invalidation flow
- API contracts affecting routing/graph/history
- data schema affecting routing inputs/outputs
- client/server execution split (offline vs fallback behavior)
- security/access control on graph/routing endpoints

For each future update, append an entry to the changelog below.

---

## Changelog

### 2026-03-29 (Baseline)
- Established single source-of-truth context file.
- Captured confirmed product/routing decisions from stakeholder discussion.
- Marked unresolved behavior for no-route handling as pending.

### 2026-03-29 (Routing V2 Backend Slice 1)
- Implemented worker state-key expansion with bus transfer count and deterministic tie-breaking.
- Implemented exp+linear walking cost and piecewise post-2 transfer exponential cost.
- Added hard cumulative walking cap and max bus transfer cap in worker pruning.
- Added config/schema/type surface for new routing tunables and response fields (`graphVersion`, `bestEffort`).
- Added graph snapshot KMZ-hash versioning and version-aware route history reuse guard.
- Added DB migrations for new preference and history metadata columns.
- Implemented routing fallback chain: dynamic walking → precomputed walking → relaxed best-effort (loosened total walking + transfer cap) when strict attempts fail.

### 2026-12-11 (Non-destructive graph rebuild)
- Removed `TRUNCATE edges, route_nodes, nodes, routes RESTART IDENTITY CASCADE` from the API rebuild and the KMZ builder. It wiped feedback, live metrics, driver availability and driver sessions, deleted admin-drawn routes, and reissued route ids under `travel_history.route_ids`.
- Added `routes.source`, `routes.source_key` (unique), `routes.retired_at` and the `graph_builds` table (`back/src/db/setup.ts`).
- Builder: upserts routes by `source_key`, retires instead of deleting, keeps admin routes and includes them in transfer-node detection, stages the graph in TEMP tables and swaps it in one transaction, inserts `base_price = 3000` for new routes, records the KMZ sha256. Reads `DATABASE_URL` when no `--dbname` is given; the API no longer passes the DB password in argv.
- First build on an existing DB adopts pre-identity routes whose name matches a placemark (ids kept) and marks the rest `source = 'admin'` (logged as a warning).
- Graph cache: never clears the served snapshot; rebuild replaces it only after a successful post-swap load; failed background rebuilds no longer raise an unhandled rejection. `getStatus()` adds `isStale` and `lastLoadError`.
- `graphVersion` is now KMZ-hash based (format above). Existing `travel_history.graph_version` values (old DB-row hashes) will not match, so each cached route is recomputed once.
- Retired routes are excluded from the routing graph, `GET /busses`, feedback submission and driver check-in.
- Admin route create/delete take the graph advisory lock and return 409 during a rebuild.
- Verification: `npm run verify:rebuild [-- --seed]` runs the builder and fails if any row in the protected tables changed or any route id moved; `src/services/__tests__/graphCache.test.ts` covers snapshot serving during rebuild and on failure.

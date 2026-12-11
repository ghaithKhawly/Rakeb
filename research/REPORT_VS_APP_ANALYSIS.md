# Rakeb: Report vs. Codebase Audit and Research Conversion Plan

- **Report audited:** `FINAL_Adaptive_Public_Transport_System_Report_final_3.docx` (all chapters + Arabic abstract)
- **Code audited:** branch `claude/vibrant-lovelace-3otwq8` @ `c2582a1`
- **Date:** 2026-12-11

## 0. 🔍 How this was checked

| Check | How |
|---|---|
| Report claims | Read every chapter, table and the Arabic abstract; extracted each claim with its section |
| Backend | Read the DB schema (`back/src/db/setup.ts`), every handler, `routingWorker.ts` + helpers, `routingMetrics.ts`, `graphCache.ts` |
| Frontend | Read the screens, `services/busApi.ts`, `hooks/useBusApi.ts`, `package.json` |
| Graph numbers | Re-ran the canonical builder's logic offline on `script/busses.kmz` → `research/repro_graph_stats.py` |
| Cost model | Ran the **real** `routingWorker.ts` on a 5-node toy graph → `research/negative_cost_repro.mjs` |
| Literature | Checked 4 key citations with web search (links inline) |

**Not done:** no PostgreSQL instance, no app run on a device, no live API latency measurement.

Reproduce:

```bash
pip install shapely numpy scikit-learn
python research/repro_graph_stats.py script/busses.kmz
```

```bash
cd back && npm install && node ../research/negative_cost_repro.mjs
```

---

## 1. 🧾 Verdict

- Of **37 checkable claims**: **10 implemented**, **11 partial or different**, **15 missing**, 1 unverifiable.
- The report's main selling point, **offline on-device routing with SQLite**, does not exist. The report's own Table 3.4 says "Offline routing: No" for Rakeb while the abstract, 1.3, 2.5, 3.4 and 7.4 claim it.
- **Three cost-model formulas in the report are not what the code does.** One of them (the transfer penalty) goes negative and makes routing fail. I reproduced this on the real worker.
- **The Chapter 6 graph statistics (685 nodes / 1,948 edges) cannot be reproduced** from the code and data in the repo. 685 is exactly the point count of the hand-made legacy `script/nodes.kmz`.
- **Chapter 6 "Testing" has no empirical evaluation.** It reports compile/lint results and hand-computed formula values. The repo has a route-quality audit (48/60 routes flagged, 34 high-severity) that the report leaves out.
- **Research potential is real** but narrower than claimed. The defensible core is: building a routable graph from unstructured route polylines, plus preference-aware routing on a hail-and-ride network (Damascus), plus Arabic origin/destination parsing. To publish, you need a correct cost model, a real evaluation against baselines and an honest novelty claim.

---

## 2. 📋 Report vs. App: Feature Matrix

Legend: ✅ implemented · ⚠️ partial / differs from report · ❌ missing · ❓ cannot verify from repo

### 2.1 Routing core

| # | Report claim (section) | Status | Evidence |
|---|---|---|---|
| 1 | Weighted A\* with 5 user weights + availability term (2.2, 5.7) | ✅ | `back/src/workers/routingWorker.ts`, `routingWorkerHelpers.ts` → `computeCost` |
| 2 | Admissible heuristic (haversine / 80 km/h) "guarantees optimality" (2.2, 5.7) | ⚠️ | Heuristic is coded as described. The optimality guarantee is false (§3.1, §3.2). |
| 3 | State-aware tracking of the current line → transfer penalty (5.7) | ✅ | `makeStateKey` = node \| route \| transfers \| longWalk \| busDistanceBucket |
| 4 | Transfer penalty is zero for ≤2 transfers, exponential after (6.2.3) | ❌ | Not clamped. It is **negative** at 0–1 transfers and is charged on **every bus edge** (§3.1). |
| 5 | Travel time adjusted by reported slowness (2.6, 5.7) | ❌ | `effective_slowness_multiplier` is computed and stored, but the worker never reads it |
| 6 | Price/crowding blended by confidence: `(1−c)·base + c·reported` (2.6) | ❌ | `confidence_score` is stored and unused. `effective_price` = raw average. `base_price` is never used in routing. |
| 7 | Availability = active drivers / max buses; strict vs fail-open (2.6, 6.2.5) | ✅ | `services/routingMetrics.ts`, strict check in `routingWorker.ts` |
| 8 | Grid spatial index for walking neighbours (2.3) | ✅ | `findNearbyNodeIds`. The start anchor does a full O(N) scan + sort. |
| 9 | Walking edges between nodes within 500 m (2.8) | ⚠️ | Uses the user cap (DB default 1000 m; UI presets 300/800/1500 m) with up to 12 neighbours |
| 10 | Route alternatives: fastest / fewer transfers / less walking (4.4.2) | ⚠️ | 5 profiles exist (`buildAlternativeProfiles`). **"Fewer Transfers" always fails** (§3.1) and the error is swallowed. |
| 11 | Search budget of 80,000 expanded states (6.2.2) | ⚠️ | Default is **220,000**. 80,000 is only the floor (`Math.max(80_000, env ?? 220_000)`). |
| 12 | Routing on a separate thread (4.3) | ✅ | One `worker_thread`, no pool. All routing requests are serialized through it. |

### 2.2 Graph pipeline and admin

| # | Report claim | Status | Evidence |
|---|---|---|---|
| 13 | KMZ → Douglas-Peucker 0.0005° → endpoints / intersections / parallels < 200 m → densify 400 m → DBSCAN 10 m → edges (2.7, 6.1) | ✅ | `script/build_graph_from_kmz.py` |
| 14 | Built with PostGIS `ST_Intersection`, `ST_ClosestPoint`, `ST_LineSubstring` (2.4, 2.7, 2.8) | ❌ | The builder uses **Shapely** (`intersection`, `nearest_points`, `substring`). PostGIS only stores and indexes. |
| 15 | 46 routes → 1,650 candidates → 685 nodes, 1,948 edges (Abstract, 6.3.3) | ❌ | Not reproducible (§3.3) |
| 16 | Admin uploads KMZ files (1.4, 1.5, 4.4.4, 4.5) | ❌ | No upload endpoint or UI. Rebuild reads a server-side path (`GRAPH_KMZ_FILES`). The app parses a *bundled* KMZ for display only. |
| 17 | Admin triggers rebuild and sees build status / error logs (4.4.2, 4.5, 5.5.2) | ⚠️ | The API exists (`POST /graph/invalidate?rebuild=true`, `GET /graph/cache` returns status). The admin UI has **no rebuild button**. It only refreshes counts and never shows status or errors. |
| 18 | Rebuild keeps serving the old graph (implied 4.3; README) | ❌ | `invalidate()` nulls the snapshot *before* the TRUNCATE, so requests during a rebuild read empty or partial tables |
| 32 | Edit / join routes (4.1, 4.2) | ❌ | Admin can add (draw + OSRM snap) and delete only |
| 33 | Admin edits route prices (4.4.2) | ⚠️ | Only a global "+10% to all routes" button |

### 2.3 Mobile and offline

| # | Report claim | Status | Evidence |
|---|---|---|---|
| 19 | Offline routing: graph in SQLite, A\* on device, < 100 ms (Abstract, 1.3, 2.5, 3.4, 7.4, Arabic abstract) | ❌ | No `expo-sqlite` and no client-side router. Every route is a server call, and the worker also calls **public OSRM servers** for every walking and bus leg (`walkingRoutingApi.ts`, `busRoutingApi.ts`). |
| 20 | Clients download the graph (2.5) | ⚠️ | `GET /api/busses/graph` exists; the app never stores the result |

### 2.4 Feedback and data

| # | Report claim | Status | Evidence |
|---|---|---|---|
| 21 | Submit price, crowding 1–5, slowness 1–5, comment (2.6, 4.4.2) | ✅ | Plus a speed level. **Comments are write-only**: no screen or endpoint shows them. |
| 22 | Time-dependent ratings (4.1) | ❌ | One row per (user, route), overwritten on each submit. All-time average, no time window or decay. |
| 23 | Admin views feedback per route (4.2, 4.4.2) | ⚠️ | Aggregates only (`/bus/feedback/summary`, `/bus/live-metrics`) |
| 24 | Crowding/slowness warnings in route output (4.4.4, 4.5, A3) | ❌ | No warnings field in `NavigationRouteResult` |
| 25 | "Reduce overcrowding by distributing passenger load" (Intro, objective 2) | ❌ | No load-distribution mechanism and no measurement. Crowding is only a per-user cost term. |
| 26 | Collect *anonymous* usage data for planning (1.3) | ⚠️ | `travel_history` stores origin/destination + day/hour **per `user_id`** (not anonymous). No export or analytics. |

### 2.5 Users and roles

| # | Report claim | Status | Evidence |
|---|---|---|---|
| 27 | JWT, password hashing, role-based authorization (4.3) | ✅ | bcrypt; registration forces `rider`; every admin handler checks the role |
| 28 | Manage users: create / update / enable / disable / **block** (4.1, 4.2) | ❌ | Only promote/demote driver, API-only. No active/blocked column on `users`. |
| 29 | Driver check-in / check-out (4.2, 4.4.2, 5.4.3) | ⚠️ | The backend is solid (row locks, partial unique index). **There is no driver screen in the app.** The "minimal training" feasibility argument (1.6) has nothing to train on. |
| 30 | Driver incident reports (4.4.4, 4.5) | ❌ | — |
| 31 | Admin views checked-in / checked-out buses (4.2) | ⚠️ | Active count per route only; sessions can't be listed |
| 34 | Arabic text trip resolution with session context + clarification (1.5, 5.4.2) | ✅ | `back/src/nlp/*` |
| 35 | Travel history view / delete (4.4.2) | ✅ | Plus result reuse keyed by graph version |
| 36 | Any city / any authority can register routes (1.4, 1.6) | ❌ | Single-tenant; Damascus landmarks and NLP are hard-coded |
| 37 | Deployed on Supabase / Railway, APK / TestFlight (1.6, 1.7) | ❓ | No deployment config in the repo |

### 2.6 Built but missing from the report (your undersold assets)

| Asset | Where | Research value |
|---|---|---|
| Route-quality audit: 60 origin/destination cases, issue taxonomy, severity scores | `front/scripts/route_logical_audit.mjs`, `front/reports/` | **A ready-made evaluation harness** |
| H3 graph builder + `benchmark_routing_models.py` | `script/` | **A ready-made baseline** |
| Fallback chain dynamic → precomputed → relaxed best-effort (`bestEffort` flag) | `routes/handlers/routingHandlers.ts` | Method detail. The precomputed step is a no-op with the canonical builder (§3.6). |
| Long-walk spacing constraint + multi-dimensional A\* state | `routingWorker.ts` | Method detail |
| OSRM foot routing for walking legs; OSRM road snapping for drawn routes | `workers/*Api.ts`, admin handlers | Method detail |
| `travel_history` with day/hour + PostGIS origin/destination geometry | `db/setup.ts` | Origin-destination demand dataset (with consent) |
| 11 Jest tests for the NLP resolver | `back/src/nlp/__tests__/` | The report says no tests exist |
| Bilingual Arabic/English RTL UI, shareable route links | `front/` | Usability |

---

## 3. 🐞 Defects That Break Report Claims (with evidence)

### 3.1 The transfer penalty is negative, which causes negative cycles (confirmed)

`routingWorkerHelpers.ts` → `buildBusEdge`:

```ts
const transferCost = TRANSFER_REF * coeff * (Math.exp(rate * (transfersAfter - 2)) - 1); // no max(0, ·)
```

It is computed on **every bus edge**, not once per transfer:

| transfersAfter | Per-edge transfer term |
|---:|---:|
| 0 | **−0.399** |
| 1 | **−0.275** |
| 2 | 0 |
| 3 | +0.613 |

Bus edges are stored in both directions, so A→B→A on the same route is a cycle. Its cost is negative whenever `w_speed·s + w_crowd·c < 0.399·w_transfer`. Two ordinary cases meet that condition:

- **The built-in "Fewer Transfers" profile with zero feedback.** Its normalized weights are transfer 0.559, speed 0.095 and crowding 0.112, which gives a per-edge cost of **−0.120**.
- **The default balanced profile on any route rated fast (5) and uncrowded (1)**, which gives a per-edge cost of **−0.080**.

The real worker on a toy graph (`research/negative_cost_repro.mjs`):

```
balanced profile, no feedback:           OK   totalCost=0.595, transferComponent=-1.596 (on a 0-transfer trip)
'Fewer Transfers' profile, no feedback:  FAILED  Routing search budget exceeded (220,001 states)
balanced, route rated fast + uncrowded:  FAILED  Routing search budget exceeded (220,001 states)
```

**Consequences**

- Good feedback makes a route unroutable, so the "feedback-driven adaptation" punishes the best routes.
- The "Fewer Transfers" alternative never appears; the exception is caught and logged.
- The A\* optimality claim is invalid, because A\* requires non-negative edge costs.
- Clients receive negative transfer components in the cost breakdown.
- Report Table 6.3.2 lists only the values at 2 or more transfers, which hides the problem.

**Fix:** charge the transfer penalty once per boarding as `ΔT(k) = max(0, f(k) − f(k−1))`, never per edge. Add a unit test asserting every edge cost is > 0.

### 3.2 The bus "speed" cost is not travel time

- `speedComponent = (5 − speedScore) / 4` **per edge** (0.5 with no feedback), regardless of the edge's length or time.
- Crowding (0.5) and availability work the same way.
- So a bus leg's cost scales with the **number of graph edges traversed**, not with minutes or kilometres. Densification adds nodes, which makes buses look more expensive relative to walking. `edge.travel_time` is used only for the ETA.
- The heuristic is in time units (distance / (22.22 m/s × 600 s)), while bus costs are in "feedback units per edge". Mixing the two breaks admissibility; for example, a route rated 5 has zero speed cost while h still decreases.

**Fix:**

- speed = `travel_time × slowness_multiplier / T_REF`
- crowding = `crowding_level × in-vehicle time`
- availability = expected wait time derived from active vehicles
- Then prove `h ≤ true cost`.

### 3.3 The graph statistics can't be reproduced

| | Report | Current code (densify 400 m) | No densification | Legacy `nodes.kmz` | H3 builder (`COMPARISON_ANALYSIS.md`) |
|---|---:|---:|---:|---:|---:|
| Routes | 46 | 46 | 46 | — | 46 |
| Candidates | 1,650 | 2,001 | 1,012 | — | — |
| Final nodes | **685** | **1,584** | 664 | **685 points** | 515 |
| Directed edges | **1,948** | **4,852** | 2,874 | — | 2,504 |

The repo contains three different graphs; the report cites a fourth set of numbers that matches the hand-drawn legacy node file. A reviewer who clones the repo will find this in minutes.

### 3.4 A graph rebuild destroys the collected data

Both `graphCache.clearGraphTables()` and the Python builder run:

```sql
TRUNCATE TABLE edges, route_nodes, nodes, routes RESTART IDENTITY CASCADE
```

- `CASCADE` also truncates every table with a foreign key to `routes`: **`bus_feedback_reports`, `route_live_metrics`, `route_driver_availability`, `driver_sessions`**.
- `RESTART IDENTITY` reissues route IDs, so `travel_history.route_ids` (a plain `int[]` with no foreign key) **now points to different routes**.
- Admin-drawn routes are not in the KMZ, so a rebuild deletes them too.

Every KMZ change wipes all crowd feedback and silently corrupts the history. That defeats objective 4 ("collect usage data… inform future transport planning") and rules out any longitudinal study.

### 3.5 Distances are computed as degrees × 111,000

- The builder measures Euclidean length in degrees × 111,000 m. At 33.5° N, one degree of longitude is about 92.8 km, so east-west lengths are overstated.
- Measured over all 4,852 edges against haversine: **mean +9.8%, max +19.8%**. Bus distances and ETAs are biased upward, and the 200 m transfer threshold behaves differently east-west than north-south.
- **Fix:** project to EPSG:32637 (UTM 37N) or use `geography`.

### 3.6 Smaller defects

- **Admin-drawn routes:** every densified point becomes a new node, with no intersection or transfer detection against existing routes. They connect to the network only through walking edges.
- **Dead fallback step:** the canonical builder writes no `route_id IS NULL` edges, so `walkingAdjacency` is always empty and the "precomputed walking" step does nothing.
- **Overlapping corridors:** when two routes intersect along a *line*, the builder adds no node and skips the close-parallel check. One route pair today; more as the KMZ grows.
- **Missing base price:** the builder inserts `base_price = NULL`; it is only patched to 3000 the next time the server boots.
- **Disconnected nodes:** the bus-only graph has 4 connected components (1,581 nodes + 3 isolated nodes).
- **Rating manipulation:** no trip is required to rate a route, so one person with several accounts can stuff ratings.
- **Latency risk:** one worker runs up to 5 profiles plus exploratory attempts **sequentially** per request, each calling third-party demo OSRM servers per leg. Latency and uptime depend on servers you don't control.
- **README drift:** the README says RBAC hardening is open (it's done) and that history expires after 90 days (not implemented). It also mentions an optional Groq LLM pass and a `docs/` folder (both absent), and says the graph version is a KMZ hash (it's a hash of the DB rows).

---

## 4. 📑 Analysis of the Report Itself

### 4.1 Scorecard

| Dimension | Grade | Main issue |
|---|---|---|
| Problem definition | Weak | One-sentence problem statement; objectives aren't measurable; no research questions |
| Novelty claim | Overstated | "First to model boarding anywhere". GTFS already has `continuous_pickup` / `continuous_drop_off` for hail-and-ride, route-wide or per segment ([gtfs.org continuous stops](https://gtfs.org/schedule/examples/continuous-stops/), [flexible services](https://gtfs.org/getting-started/features/flexible_services/)). Your own model is itself virtual stops every ≤400 m. |
| Literature review | Weak | 10 references, about 4 on-topic; 4 paragraphs on a thesis-writing framework; core routing literature missing; at least 2 wrong citations |
| Method description | Mixed | The graph pipeline is described well; the cost model as described ≠ as implemented |
| Evaluation | Missing | Compile, lint and hand-computed formula values are not testing. No baselines, no measured latency, no ground truth, no users. |
| Internal consistency | Poor | See 4.2 |
| Writing | Needs an edit | Paraphraser artifacts, typos, broken TOC |
| Reproducibility | Poor | No code version, no dataset release, numbers can't be reproduced |

### 4.2 Internal contradictions

- **Offline:** the Abstract, 1.3, 2.5, the 3.4 "Advantages" list, 7.4 and the Arabic abstract all claim offline routing. **Table 3.4 says "Offline routing: No."**
- **ULTRA:** 2.9 says ULTRA "inspired our *on-the-fly* spatial queries"; 3.2 says "we borrowed the idea of *precomputing*". These are opposites.
- **Cost components:** the Arabic abstract says five; 6.2.3 lists six (including availability).
- **Parameters:** 2.8 says walking ≤ 500 m (code: user cap, 1000 m default); 6.2.2 says 80,000 expansions (code: 220,000).
- **Sources presented as results:** the abstract says "Results from related studies show…", which is literature, not results.
- **Unmeasured claims:** the abstract and 7.1 claim the system "reduces unnecessary transfers and walking distance", but no chapter measures it.
- **"100% success":** the Arabic abstract claims a 100% success rate. The only supporting evidence is the omitted April audit, where 60/60 cases returned a route but **48/60 had quality issues and 34 were high-severity**.
- **Tests:** 6.2 says "no dedicated unit-test suite" while `back/src/nlp/__tests__` holds 11 Jest tests.
- **Scalability:** 4.3 calls "dynamically built graph" scalability. That is extensibility.
- **Cover and front matter:** the cover says June 2026, the approval page April 2026, and a stray "no" sits on the cover. Names are spelled two ways ("Tarek/Tareek Barhoum", "Walaa/Wlaa Owier"). The title appears as "Rakeb: Adaptive Transport Optimization Planner" and as "Adaptive Public Transport System". There are two sections numbered 2.9.

### 4.3 Literature review and references

| Problem | Fix |
|---|---|
| SETF [10] fills 4 paragraphs of "Related Works". It is a thesis-writing framework, not transit work. | One sentence in a "Development methodology" paragraph |
| [4] Weicker is cited as *J. Transport Geography* vol. 98 pp. 103–115. The paper "Marshrutka (in)formality in southern Russian cities…" appeared in **Geoforum** ([SSOAR record](https://www.ssoar.info/ssoar/handle/document/77732)). | Correct the journal, year and pages |
| [6] "ULTRA (Bast et al., 2016)" is wrong. ULTRA is **Baum, Buchhold, Sauer, Wagner, Zündorf, ESA 2019** ([arXiv 1906.04832](https://arxiv.org/abs/1906.04832), [LIPIcs](https://drops.dagstuhl.de/entities/document/10.4230/LIPIcs.ESA.2019.14)). Its whole point is *unlimited* transfers, the opposite of how the report describes it. | Cite it correctly. Cite Bast et al. 2016 separately as the survey "Route Planning in Transportation Networks". |
| [7] Digital Matatus has no URL and isn't peer-reviewed | Cite Williams, White, Waiganjo, Orwa, Klopp, *J. Transport Geography* 49 (2015) 39–51 ([RePEc](https://ideas.repec.org/a/eee/jotrge/v49y2015icp39-51.html)) |
| [1] Cervero (2000) is used to back present-day claims about NYC, Miami, Ukraine, Georgia, etc. | Use current sources or cut the country list |
| NAVER Labs, OTP, Trufi, Wa-ka, 2GIS and Transit App have no citations; competitor table cells are unsourced | Cite them or remove the cells |
| Kumar 2011 (SSATP DP 13) is about the political economy of motorcycles | Check that the "word-of-mouth" claim is actually in it |

**Missing core references.** These are from memory; verify each DOI before citing:

- RAPTOR: Delling, Pajor, Werneck, *Transportation Science* 2015
- Connection Scan Algorithm: Dibbelt, Pajor, Strasser, Wagner, *ACM JEA* 2018
- Multi-criteria label setting: Martins 1984
- Informal transit mapping: Klopp & Cavoli, *Transport Reviews* 2019
- AccraMobile, smartphone mapping in Accra: Saddier et al., TRR 2016
- Paratransit: Behrens et al., *Paratransit in African Cities* (2015)
- Crowd-sourced transit information: OneBusAway (Ferris et al., CHI 2010); Tiramisu (Zimmerman et al., CHI 2011)
- Minibus routing / paratransit simulation: TU Berlin VSP group ([Röder 2013](https://svn.vsp.tu-berlin.de/repos/public-svn/publications/vspwp/2013/13-11/Roeder2013Minibus.pdf))

### 4.4 The evaluation chapter

What Chapter 6 actually shows:

- `npm run build`, `npm run lint` and `py_compile` pass.
- Constants are copied from the code.
- Formula outputs are computed by hand.

This validates arithmetic, not the system. The following are asserted but never measured:

- "typically explores fewer than 500 states"
- "sub-second response"
- "under 1 s for 46 routes; under 10 s for 200 routes"
- "1–2 extra nodes per segment longer than 800 m"
- "< 100 ms on today's smartphones"

### 4.5 Quick editorial fixes (if the junior report must be resubmitted)

- Rebuild the TOC: anchors point to the wrong sections, and there are two sections numbered 2.9.
- Fix typos: Sequance, Tesolution, Draigram, Descussion, Comparision, Fronted.
- Expand the abbreviations list beyond 3 entries: GTFS, KMZ/KML, OSRM, JWT, DBSCAN, RBAC, OTP, ETA, NLP, SRID, PostGIS.
- Remove paraphraser residue: the last paragraph of 2.4 and the duplicated "matatus in Kenya" sentences in 3.1.
- Align every number and formula with the code. Otherwise, state that they describe the *intended* design.

---

## 5. 🔬 Turning It Into Research

### 5.1 Choose one contribution

| Option | Contribution | Already built | Extra work | Publishability |
|---|---|---|---|---|
| **A. Algorithmic / GIS** | Routable graph from unstructured route polylines + preference-aware routing for hail-and-ride networks; sensitivity analysis + baselines | Builder, worker, audit, H3 baseline | Fix the cost model; line-projection boarding; experiments | **Highest** |
| B. Crowdsourcing | Robust, confidence-weighted crowd estimates of crowding, price and speed | Schema, aggregation | Estimator, simulation, real reports | Medium; needs data |
| C. Arabic NLP | Extracting origin/destination from dialect transit queries | Resolver, 11 tests | Labeled dataset, baselines | Medium; short paper |
| D. Dataset | Open Damascus informal network (46 routes) + derived graph | KMZ | Provenance, licence, documentation | Good companion |
| E. System paper | "We built an app" | Everything | User study | Low; rejected without evaluation |

**Pick A as the main paper and release D with it (Zenodo DOI).** Fold B in as a simulation subsection. Write C separately if someone owns it.

Working title: *"Journey Planning on Stop-Free Hail-and-Ride Networks: Graph Construction from Route Polylines and Preference-Aware Search. A Damascus Case Study."*

Contributions (each must be measurable):

1. **C1.** A formal algorithm that builds a sparse routable graph from unstructured route polylines, with a parameter sensitivity analysis.
2. **C2.** A cost model with proofs: non-negative edges, an admissible heuristic and preference profiles.
3. **C3.** An empirical evaluation on Damascus, plus a second city for generalization, against stop-based baselines.
4. **C4.** Open code and dataset.

### 5.2 Research questions

| RQ | Question | Primary metric |
|---|---|---|
| RQ1 | How do the transfer threshold, merge tolerance, densification gap and simplification tolerance trade graph size against access walking and route quality? | nodes/edges/MB vs median access walk vs audit issue rate |
| RQ2 | Does true "board anywhere" (projecting the origin onto route polylines) beat node-based boarding and fixed virtual stops every 300/500 m? | access + egress walk, total time, coverage (share of O-D pairs with a feasible route) |
| RQ3 | Are the preference profiles Pareto-efficient and actually distinct? | share of returned routes on the exact Pareto front (multi-criteria label setting on a sample) |
| RQ4 | How fast and how robustly do crowd estimates converge under noisy or adversarial reports? | estimation error vs number of reports; change in chosen route |
| RQ5 | How accurate are ETAs against field GPS traces? | MAE / MAPE in minutes |

### 5.3 Engineering prerequisites (P0, before any experiment)

1. **Transfer cost:** charge once per boarding, clamped ≥ 0 (§3.1). Add a property test that every edge cost is > 0.
2. **Time-based costs:** in-vehicle time × slowness multiplier; crowding × time; wait time from availability (§3.2). Prove that h ≤ true cost.
3. **Confidence blending:** implement the formula the report describes, or a Bayesian prior, which is better for RQ4. Use the slowness multiplier in the ETA.
4. **Metric CRS:** switch to EPSG:32637 for every length (§3.5).
5. **Non-destructive rebuild:** build into staging tables or a schema, swap atomically and keep serving the old snapshot. Use stable route IDs (hash of the name or geometry). No `CASCADE` into feedback.
6. **Instrumentation:** per-request latency, expanded states, success flag, fixed seeds. Version the graph by KMZ hash.
7. **Offline:** either build it (expo-sqlite + port the worker + measure on 2–3 phones) or drop it from the claims. **Recommendation: drop it.** It isn't needed for contribution A.
8. **Line-projection boarding:** project the origin onto nearby route linestrings, insert temporary nodes and route from them. This is what "board anywhere" actually means, and it is your RQ2 treatment.

### 5.4 Data and ground truth

| Need | Source |
|---|---|
| Network | `script/busses.kmz`: document who traced it, when and how it was validated, plus the licence |
| Second city | Digital Matatus Nairobi data ([project](https://dusp.mit.edu/projects/digital-matatus)); use `shapes.txt` polylines as "unstructured routes" (check the licence) |
| O-D sample | ≥ 500 random pairs stratified short/medium/long (as the audit already does) + consented real O-D pairs from `travel_history` |
| Ground truth | 40–60 field trips with a GPS logger across routes and times of day: wait, in-vehicle time, walk, fare |
| Expert judgement | 5–10 daily riders rate 30 recommended routes (Likert); report Krippendorff's α |
| Feedback | 2–4 week pilot; otherwise simulation only |

### 5.5 Experiments

| ID | Experiment | Baseline(s) | Metrics |
|---|---|---|---|
| E1 | Parameter sweep: transfer threshold {100, 150, 200, 300 m}, merge {5, 10, 20, 40 m}, gap {200, 400, 800 m, off}, DP tolerance {0, 1e-4, 5e-4°} | Current defaults; H3 builder | Graph size, access walk, success rate, audit issue rate, latency |
| E2 | Boarding model | Node-based (current); fixed stops every 300/500 m | Walk, total time, coverage |
| E3 | Cost model ablation (drop one component at a time) + Pareto check | Single-criterion Dijkstra (time); exact multi-criteria label setting | Hypervolume, share on the front, distinctness of alternatives |
| E4 | Feedback estimator simulation (noise σ, adversarial fraction, drift) | Raw mean (current) vs confidence blend vs Bayesian vs time decay | RMSE vs number of reports; route flips |
| E5 | Field validation | Expert / local routes | ETA MAE/MAPE, acceptability rating |
| E6 | Scalability: 46 → 200 → 500 routes (Nairobi + synthetic) | — | Build time, memory, p50/p95 latency, expanded states |
| E7 | (Optional) Arabic O-D resolution on ~300 labeled queries | Plain fuzzy match; an LLM | Accuracy, clarification rate |

**Statistics:**

- Paired O-D comparisons: Wilcoxon signed-rank + rank-biserial effect size.
- Report medians, IQR and bootstrap 95% CIs.
- Fix the parameter grids before running (pre-register them in the repo).
- Re-run `route_logical_audit.mjs` on the fixed code and report its issue rate as a quality metric.

### 5.6 Paper outline (IEEE, 8–10 pages)

1. **Introduction:** informal transit, the gap, 3–4 contributions, the Damascus case.
2. **Related work:** informal transit mapping · transit routing algorithms (RAPTOR, CSA, ULTRA, survey) · hail-and-ride standards (GTFS continuous stops) · crowd-sourced transit info · multi-criteria shortest paths.
3. **Problem formulation:** formal definitions (route polylines, hail-and-ride boarding, generalized cost, constraints).
4. **Method:** graph construction (pseudocode + complexity), boarding model, cost model with non-negativity and admissibility proofs, feedback estimator.
5. **Experimental setup:** datasets, O-D sampling, baselines, metrics, hardware, code version.
6. **Results:** E1–E6 with tables and plots and statistical tests.
7. **Discussion, limitations, threats to validity.**
8. **Conclusion and future work.** Offline routing goes here.

Appendix: reproducibility (git tag, Zenodo DOI for data and code).

### 5.7 Venues (check current calls for papers and deadlines)

| Venue | Fit |
|---|---|
| IEEE ITSC (conference) | Applied ITS; a good first target |
| ATMOS (algorithmic transport workshop, OASIcs) | Only if the algorithmic contribution (C1/C2 + proofs) is strong |
| ACM SIGSPATIAL (GIS) | Graph construction from geometry |
| *Journal of Transport Geography* / *Transport Reviews* / *Research in Transportation Economics* | Informal-transit angle; needs a strong field component |
| IEEE Access | Faster, open access; acceptable fallback |

A realistic path is an arXiv preprint first, then ITSC or IEEE Access.

### 5.8 Timeline (10 weeks)

| Weeks | Work |
|---|---|
| 1–2 | P0 fixes + tests + instrumentation; tag `v-research-0` |
| 3 | E1, E2 |
| 4 | E3, E4 |
| 5–6 | Field trips (E5); ethics approval obtained beforehand |
| 7 | E6 (+ E7) |
| 8–9 | Writing |
| 10 | Supervisor review, preprint, submit |

### 5.9 Threats to validity and ethics

- **Internal validity:** accuracy of the KMZ traces; the 25 km/h constant speed; the DP simplification tolerance; feedback self-selection.
- **External validity:** a single city; informal networks change frequently, so freeze and date the dataset.
- **Construct validity:** generalized-cost weights are arbitrary. Elicit them (a short preference survey) or report sensitivity.
- **Ethics:** GPS traces and travel history are personal data. You need consent, spatial cloaking (≥ 100–200 m), removal of `user_id` from exports and university ethics approval before the field study.

---

## 6. 🛠️ Priority Fix List

| Priority | Item | Section |
|---|---|---|
| P0 | Clamp the transfer cost and charge it once per boarding | §3.1 |
| P0 | Make bus costs time-based; make the heuristic admissible | §3.2 |
| P0 | Non-destructive rebuild with stable route IDs | §3.4 |
| P0 | Regenerate graph stats from the code; correct the report | §3.3 |
| P0 | Implement offline routing or remove the claim | §2.3 |
| P1 | Confidence blending + slowness multiplier in the ETA | §2.1 #5–6 |
| P1 | UTM distances in the builder | §3.5 |
| P1 | Driver screen (check-in/out); admin KMZ upload; rebuild button + status | §2.2, §2.5 |
| P1 | Crowding/slowness warnings in the route response | §2.4 #24 |
| P2 | User management / blocking; edit routes; incident reports | §2.5 |
| P2 | Show feedback comments to admins; time-windowed ratings | §2.4 |
| P2 | Fix README drift | §3.6 |

---

## TL;DR

- **15 of 37 claims are missing and 11 are partial.** The biggest gaps: no offline routing, no driver UI, no KMZ upload, no user management/blocking.
- **The cost model as implemented is not the one in the report.** The transfer term goes negative, and the "Fewer Transfers" profile and positive feedback both make routing fail (reproduced).
- **The report's graph numbers and "testing" can't support publication.** Regenerate the numbers from the code and run a real evaluation with baselines.
- **Research path:** fix P0 → paper A (graph construction + preference-aware hail-and-ride routing, Damascus + Nairobi) + an open dataset. About 10 weeks.

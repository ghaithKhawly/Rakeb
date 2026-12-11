#!/usr/bin/env python3
"""
KMZ -> graph builder for Damascus public transit (non-destructive rebuild).

Routes
- Reads bus routes (LineString placemarks) from one or more KMZ files.
- Upserts them into `routes` by a stable `source_key`, so route ids survive
  rebuilds. Placemarks are matched to existing routes by name; repeated names
  are paired by geometric closeness, not document order.
- KMZ routes that disappeared from the KMZ are retired (`retired_at`), never
  deleted. A retired route that comes back is reactivated with the same id.
- Admin-drawn routes (`source = 'admin'`) are kept as they are and fed into the
  graph build, so they get transfer nodes with KMZ routes.

Graph
- nodes / route_nodes / edges are built for every active route into TEMP
  staging tables:
    * route endpoints
    * route intersections, and midpoints where two routes pass within 200 m
    * access nodes so no gap along a route exceeds GRAPH_ROUTE_ACCESS_GAP_M
    * nodes within 10 m merged
- One transaction then upserts the routes, replaces the live graph from staging
  and records the build in `graph_builds`. Readers see the previous graph until
  COMMIT. Tables that reference `routes` (feedback, live metrics, driver
  availability and sessions) are never touched.
- The KMZ sha256 goes into `graph_builds`; the API derives graphVersion from it.

Needs the schema from back/src/db/setup.ts: start the API once after upgrading.

Usage
  python script/build_graph_from_kmz.py script/busses.kmz          # uses $DATABASE_URL
  python script/build_graph_from_kmz.py a.kmz --dbname bus --user postgres --host localhost
  (password: --password, or PGPASSWORD / ~/.pgpass)
"""

import argparse
import hashlib
import math
import os
import sys
import time
import zipfile
from collections import defaultdict
from xml.etree import ElementTree as ET

import numpy as np
import psycopg2
import psycopg2.extras
from shapely import wkt as shapely_wkt
from shapely.geometry import LineString, Point
from shapely.ops import nearest_points, substring
from sklearn.cluster import DBSCAN

# ----------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------
AVG_BUS_SPEED_KMH = 25.0
DEFAULT_BASE_PRICE_SYP = 3000        # same default as routes.base_price and admin-drawn routes
DEFAULT_CROWDING_TENDENCY = 'medium'
TRANSFER_DIST_THRESHOLD = 200.0      # meters
NODE_MERGE_TOLERANCE = 10.0          # meters
DEFAULT_ACCESS_GAP_M = 400.0         # meters
SIMPLIFY_TOLERANCE_DEG = 0.0005      # ~55 m
MANAGED_TRANSIT_TYPES = ('bus', 'microbus')

# Serialises graph writers: this script holds it for the whole run, the API's
# admin route create/delete handlers take it per transaction.
# Keep in sync with GRAPH_WRITE_LOCK_KEY in back/src/services/graphCache.ts.
GRAPH_WRITE_LOCK_KEY = 815200001
LOCK_WAIT_SECONDS = 60

KML_NS = {'kml': 'http://www.opengis.net/kml/2.2'}


class BuildError(Exception):
    pass


# ----------------------------------------------------------------------
# Geometry helpers
# ----------------------------------------------------------------------
def parse_coordinates(coord_string):
    points = []
    for triplet in coord_string.strip().split():
        parts = triplet.split(',')
        if len(parts) >= 2:
            points.append((float(parts[0]), float(parts[1])))
    return points


def haversine(lon1, lat1, lon2, lat2):
    R = 6371000
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def route_length_m(route_geom):
    return route_geom.length * 111000.0


# ----------------------------------------------------------------------
# KMZ input
# ----------------------------------------------------------------------
def kmz_sha256(paths):
    """sha256 over the KMZ bytes in argument order (equals `sha256sum` for one file)."""
    hasher = hashlib.sha256()
    for path in paths:
        with open(path, 'rb') as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b''):
                hasher.update(chunk)
    return hasher.hexdigest()


def parse_kmz_routes(paths):
    placemarks = []
    for kmz_path in paths:
        with zipfile.ZipFile(kmz_path, 'r') as kmz:
            kml_files = [f for f in kmz.namelist() if f.endswith('.kml')]
            if not kml_files:
                print(f"Warning: no KML found in {kmz_path}, skipping.")
                continue
            with kmz.open(kml_files[0], 'r') as kml_file:
                root = ET.parse(kml_file).getroot()

            for placemark in root.findall('.//kml:Placemark', KML_NS):
                name_elem = placemark.find('kml:name', KML_NS)
                if name_elem is None or not name_elem.text or not name_elem.text.strip():
                    continue
                line_elem = placemark.find('.//kml:LineString', KML_NS)
                if line_elem is None:
                    continue
                coords_elem = line_elem.find('kml:coordinates', KML_NS)
                if coords_elem is None or not coords_elem.text:
                    continue
                raw_coords = parse_coordinates(coords_elem.text)
                if len(raw_coords) < 2:
                    continue
                placemarks.append({
                    'name': normalize_name(name_elem.text),
                    'geom': LineString(raw_coords),
                })
    return placemarks


def normalize_name(name):
    return ' '.join(name.split())


# ----------------------------------------------------------------------
# Route identity
# ----------------------------------------------------------------------
def plan_routes(placemarks, existing):
    """
    Pair KMZ placemarks with existing route rows.

    Candidates are rows owned by the KMZ (source = 'kmz', active or retired) and
    rows from before route identity existed (source IS NULL). One placemark and
    one candidate with the same name pair directly; repeated names pair by
    smallest Hausdorff distance.
    """
    candidates = [r for r in existing if r['source'] in ('kmz', None)]
    placemarks_by_name = defaultdict(list)
    for placemark in placemarks:
        placemarks_by_name[placemark['name']].append(placemark)
    candidates_by_name = defaultdict(list)
    for row in candidates:
        candidates_by_name[normalize_name(row['name'])].append(row)

    matches = []
    new_placemarks = []
    for name, group in placemarks_by_name.items():
        rows = candidates_by_name.get(name, [])
        if len(group) == 1 and len(rows) == 1:
            matches.append((group[0], rows[0]))
            continue

        pairs = []
        for pi, placemark in enumerate(group):
            for ri, row in enumerate(rows):
                distance = (
                    placemark['geom'].hausdorff_distance(row['geom'])
                    if row['geom'] is not None else math.inf
                )
                # Ties: prefer active rows, then KMZ-owned rows, then older ids.
                pairs.append((distance, row['retired'], row['source'] is None, row['id'], pi, ri))
        pairs.sort()

        used_p, used_r = set(), set()
        for *_, pi, ri in pairs:
            if pi in used_p or ri in used_r:
                continue
            used_p.add(pi)
            used_r.add(ri)
            matches.append((group[pi], rows[ri]))
        new_placemarks.extend(p for pi, p in enumerate(group) if pi not in used_p)

    matched_ids = {row['id'] for _, row in matches}
    to_retire = [r for r in candidates if r['source'] == 'kmz' and r['id'] not in matched_ids and not r['retired']]
    legacy_to_admin = [r for r in candidates if r['source'] is None and r['id'] not in matched_ids]

    # Stable keys: existing ones are kept; the rest are allocated in id order, then KMZ order.
    taken = {r['source_key'] for r in existing if r['source_key']}

    def allocate_key(name):
        base = f"kmz:{name}"
        key, n = base, 2
        while key in taken:
            key = f"{base}#{n}"
            n += 1
        taken.add(key)
        return key

    matches.sort(key=lambda pair: pair[1]['id'])
    for placemark, row in matches:
        placemark['route_id'] = row['id']
        placemark['source_key'] = row['source_key'] or allocate_key(placemark['name'])
        placemark['speed_kmh'] = row['avg_speed_kmh'] or AVG_BUS_SPEED_KMH
    for placemark in new_placemarks:
        placemark['source_key'] = allocate_key(placemark['name'])
        placemark['speed_kmh'] = AVG_BUS_SPEED_KMH

    return matches, new_placemarks, to_retire, legacy_to_admin


# ----------------------------------------------------------------------
# Graph construction (pure; ids are list indexes until reserved in the DB)
# ----------------------------------------------------------------------
def build_graph(graph_routes, access_gap_m):
    """
    graph_routes: [{'id', 'geom' (simplified LineString), 'speed_kmh'}]
    Returns (nodes, route_sequences, edges):
      nodes:           [(lon, lat)]
      route_sequences: {route_id: [node_index, ...]} ordered along the route
      edges:           [(from_index, to_index, route_id, travel_time_s, distance_km, wkt)]
    """
    geom_by_route = {r['id']: r['geom'] for r in graph_routes}
    speed_by_route = {r['id']: r['speed_kmh'] for r in graph_routes}
    candidates = []  # (lon, lat, {route_id})

    # Endpoints
    for r in graph_routes:
        coords = list(r['geom'].coords)
        candidates.append((coords[0][0], coords[0][1], {r['id']}))
        if len(coords) > 1 and coords[-1] != coords[0]:
            candidates.append((coords[-1][0], coords[-1][1], {r['id']}))

    # Intersections and close parallels between route pairs
    n = len(graph_routes)
    for i in range(n):
        geom_i, id_i = graph_routes[i]['geom'], graph_routes[i]['id']
        for j in range(i + 1, n):
            geom_j, id_j = graph_routes[j]['geom'], graph_routes[j]['id']
            if geom_i.distance(geom_j) > TRANSFER_DIST_THRESHOLD / 111000:
                continue

            intersect = geom_i.intersection(geom_j)
            if not intersect.is_empty:
                if intersect.geom_type == 'Point':
                    points = [intersect]
                elif intersect.geom_type == 'MultiPoint':
                    points = list(intersect.geoms)
                else:
                    points = []  # overlapping segments: ignored, as before
                for pt in points:
                    candidates.append((pt.x, pt.y, {id_i, id_j}))
                continue

            p1, p2 = nearest_points(geom_i, geom_j)
            if haversine(p1.x, p1.y, p2.x, p2.y) < TRANSFER_DIST_THRESHOLD:
                candidates.append(((p1.x + p2.x) / 2.0, (p1.y + p2.y) / 2.0, {id_i, id_j}))

    print(f"Generated {len(candidates)} raw candidate nodes.")

    # Densification: access nodes along long gaps so first-leg boarding finds a node.
    if access_gap_m > 0:
        fractions_by_route = defaultdict(list)
        for lon, lat, route_set in candidates:
            for route_id in route_set:
                geom = geom_by_route[route_id]
                if geom.length > 0:
                    fractions_by_route[route_id].append(geom.project(Point(lon, lat), normalized=True))

        densified = 0
        for r in graph_routes:
            geom = r['geom']
            if geom.length <= 0:
                continue
            length_m = route_length_m(geom)
            if length_m <= access_gap_m:
                continue
            fracs = sorted(set(max(0.0, min(1.0, f)) for f in [0.0, 1.0] + fractions_by_route[r['id']]))
            for f1, f2 in zip(fracs, fracs[1:]):
                gap_m = (f2 - f1) * length_m
                if gap_m <= access_gap_m:
                    continue
                segments = int(math.ceil(gap_m / access_gap_m))
                for k in range(1, segments):
                    pt = geom.interpolate(f1 + (f2 - f1) * (k / segments), normalized=True)
                    candidates.append((pt.x, pt.y, {r['id']}))
                    densified += 1
        print(f"Added {densified} densification candidates (max gap {access_gap_m:.0f}m).")

    if not candidates:
        return [], {}, []

    # Merge candidates within NODE_MERGE_TOLERANCE
    X_rad = np.radians(np.array([[lat, lon] for (lon, lat, _) in candidates]))
    labels = DBSCAN(
        eps=NODE_MERGE_TOLERANCE / 6371000,
        min_samples=1,
        algorithm='ball_tree',
        metric='haversine',
    ).fit_predict(X_rad)

    clusters = defaultdict(list)
    for idx, label in enumerate(labels):
        clusters[label].append(idx)

    nodes = []
    node_routes = []
    for indices in clusters.values():
        nodes.append((
            float(np.mean([candidates[i][0] for i in indices])),
            float(np.mean([candidates[i][1] for i in indices])),
        ))
        node_routes.append(set().union(*(candidates[i][2] for i in indices)))
    print(f"After clustering: {len(nodes)} final nodes.")

    # Order each route's nodes by their projection along the route
    fractions = defaultdict(dict)  # route_id -> {node_index: fraction}
    for node_index, ((lon, lat), route_set) in enumerate(zip(nodes, node_routes)):
        for route_id in route_set:
            fractions[route_id][node_index] = geom_by_route[route_id].project(Point(lon, lat), normalized=True)

    route_sequences = {}
    edges = {}
    for route_id, by_node in fractions.items():
        ordered = sorted(by_node.items(), key=lambda item: item[1])
        route_sequences[route_id] = [node_index for node_index, _ in ordered]
        geom = geom_by_route[route_id]
        speed_kmh = speed_by_route[route_id]

        for (from_idx, f1), (to_idx, f2) in zip(ordered, ordered[1:]):
            if f1 >= f2:
                continue
            try:
                sub_geom = substring(geom, f1 * geom.length, f2 * geom.length)
            except Exception:
                sub_geom = LineString([geom.interpolate(f1, normalized=True), geom.interpolate(f2, normalized=True)])
            if sub_geom.geom_type != 'LineString':
                sub_geom = LineString([geom.interpolate(f1, normalized=True), geom.interpolate(f2, normalized=True)])

            distance_km = sub_geom.length * 111000 / 1000.0
            travel_time = distance_km / speed_kmh * 3600.0
            # Both directions, as before (direction model is a separate decision).
            for a, b in ((from_idx, to_idx), (to_idx, from_idx)):
                edges.setdefault((a, b, route_id), (a, b, route_id, travel_time, distance_km, sub_geom.wkt))

    return nodes, route_sequences, list(edges.values())


# ----------------------------------------------------------------------
# Database
# ----------------------------------------------------------------------
def connect(args):
    if args.dbname:
        return psycopg2.connect(
            dbname=args.dbname,
            user=args.user,
            password=args.password,
            host=args.host,
            port=args.port,
        )
    dsn = os.environ.get('DATABASE_URL')
    if not dsn:
        raise BuildError("Pass --dbname/--user or set DATABASE_URL.")
    return psycopg2.connect(dsn)


def check_schema(cur):
    cur.execute("""
        SELECT
          (SELECT COUNT(*) FROM information_schema.columns
           WHERE table_name = 'routes' AND column_name IN ('source', 'source_key', 'retired_at')) AS route_cols,
          to_regclass('graph_builds') IS NOT NULL AS has_builds
    """)
    route_cols, has_builds = cur.fetchone()
    if route_cols != 3 or not has_builds:
        raise BuildError(
            "Database schema is older than this builder (routes.source/source_key/retired_at "
            "or graph_builds missing). Start the API once so back/src/db/setup.ts migrates it."
        )


def acquire_graph_lock(cur):
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        cur.execute("SELECT pg_try_advisory_lock(%s)", (GRAPH_WRITE_LOCK_KEY,))
        if cur.fetchone()[0]:
            return
        if time.monotonic() >= deadline:
            raise BuildError("Another graph rebuild or admin route write holds the graph lock. Try again later.")
        time.sleep(1)


def load_existing_routes(cur):
    cur.execute("""
        SELECT id, name, type, source, source_key, retired_at IS NOT NULL AS retired,
               avg_speed_kmh, ST_AsText(geom) AS wkt
        FROM routes
        ORDER BY id
    """)
    rows = []
    for row in cur.fetchall():
        rows.append({
            'id': row['id'],
            'name': row['name'],
            'type': row['type'],
            'source': row['source'],
            'source_key': row['source_key'],
            'retired': row['retired'],
            'avg_speed_kmh': row['avg_speed_kmh'],
            'geom': shapely_wkt.loads(row['wkt']) if row['wkt'] else None,
        })
    return rows


def reserve_ids(cur, table, count):
    if count == 0:
        return []
    cur.execute(
        "SELECT nextval(pg_get_serial_sequence(%s, 'id')) FROM generate_series(1, %s)",
        (table, count),
    )
    return [r[0] for r in cur.fetchall()]


def create_staging_tables(cur):
    cur.execute("""
        CREATE TEMP TABLE staging_nodes (
          id INTEGER PRIMARY KEY,
          latitude DOUBLE PRECISION NOT NULL,
          longitude DOUBLE PRECISION NOT NULL
        );
        CREATE TEMP TABLE staging_route_nodes (
          route_id INTEGER NOT NULL,
          node_id INTEGER NOT NULL REFERENCES staging_nodes(id),
          sequence_order INTEGER NOT NULL,
          PRIMARY KEY (route_id, sequence_order)
        );
        CREATE TEMP TABLE staging_edges (
          id INTEGER PRIMARY KEY,
          from_node INTEGER NOT NULL REFERENCES staging_nodes(id),
          to_node INTEGER NOT NULL REFERENCES staging_nodes(id),
          route_id INTEGER NOT NULL,
          travel_time DOUBLE PRECISION NOT NULL,
          distance_km DOUBLE PRECISION NOT NULL,
          geom GEOMETRY(LINESTRING, 4326) NOT NULL,
          UNIQUE (from_node, to_node, route_id)
        );
    """)


def describe(rows):
    return ', '.join(f"{r['id']} ({r['name']})" for r in rows) or '-'


# ----------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description='Build the routing graph from KMZ files without destroying route data')
    parser.add_argument('kmz_files', nargs='+', help='One or more KMZ files')
    parser.add_argument('--dbname', help='PostgreSQL database name (default: use $DATABASE_URL)')
    parser.add_argument('--user', help='Database user')
    parser.add_argument('--password', help='Database password (prefer PGPASSWORD or ~/.pgpass)')
    parser.add_argument('--host', default='localhost', help='Database host')
    parser.add_argument('--port', default=5432, type=int, help='Database port')
    args = parser.parse_args()

    access_gap_m = max(0.0, float(os.getenv("GRAPH_ROUTE_ACCESS_GAP_M", str(DEFAULT_ACCESS_GAP_M))))

    kmz_hash = kmz_sha256(args.kmz_files)
    placemarks = parse_kmz_routes(args.kmz_files)
    print(f"Loaded {len(placemarks)} KMZ routes (sha256 {kmz_hash}).")
    if not placemarks:
        raise BuildError("No LineString placemarks found in the KMZ input; refusing to retire every KMZ route.")

    conn = connect(args)
    conn.autocommit = False
    cur = conn.cursor(cursor_factory=psycopg2.extras.DictCursor)
    try:
        check_schema(cur)
        conn.commit()
        acquire_graph_lock(cur)  # session-level: held until the connection closes
        conn.commit()

        # ------------------------------------------------------------------
        # 1. Plan route identity (read-only)
        # ------------------------------------------------------------------
        existing = load_existing_routes(cur)
        matches, new_placemarks, to_retire, legacy_to_admin = plan_routes(placemarks, existing)
        new_route_ids = reserve_ids(cur, 'routes', len(new_placemarks))
        for placemark, route_id in zip(new_placemarks, new_route_ids):
            placemark['route_id'] = route_id
        conn.commit()

        legacy_to_admin_ids = {r['id'] for r in legacy_to_admin}
        admin_routes = [
            r for r in existing
            if (r['source'] == 'admin' or r['id'] in legacy_to_admin_ids)
            and not r['retired']
            and r['geom'] is not None
            and r['type'] in MANAGED_TRANSIT_TYPES
        ]

        print(f"Matched {len(matches)} existing KMZ routes (ids kept).")
        print(f"New KMZ routes: {describe([{'id': p['route_id'], 'name': p['name']} for p in new_placemarks])}")
        print(f"Retiring KMZ routes no longer in the KMZ: {describe(to_retire)}")
        if legacy_to_admin:
            print(f"WARNING: pre-identity routes with no KMZ placemark are kept as admin routes: {describe(legacy_to_admin)}")
        print(f"Admin routes included in the graph: {len(admin_routes)}")

        # ------------------------------------------------------------------
        # 2. Build the graph in memory and stage it
        # ------------------------------------------------------------------
        kmz_routes = [p for p, _ in matches] + new_placemarks
        graph_routes = [
            {'id': p['route_id'], 'geom': p['geom'].simplify(SIMPLIFY_TOLERANCE_DEG, preserve_topology=True), 'speed_kmh': p['speed_kmh']}
            for p in kmz_routes
        ] + [
            {'id': r['id'], 'geom': r['geom'].simplify(SIMPLIFY_TOLERANCE_DEG, preserve_topology=True), 'speed_kmh': r['avg_speed_kmh'] or AVG_BUS_SPEED_KMH}
            for r in admin_routes
        ]
        graph_routes.sort(key=lambda r: r['id'])  # deterministic pair order

        nodes, route_sequences, edges = build_graph(graph_routes, access_gap_m)
        if not nodes or not edges:
            raise BuildError(f"Graph build produced {len(nodes)} nodes and {len(edges)} edges; live graph left unchanged.")

        node_ids = reserve_ids(cur, 'nodes', len(nodes))
        edge_ids = reserve_ids(cur, 'edges', len(edges))

        create_staging_tables(cur)
        psycopg2.extras.execute_values(
            cur,
            "INSERT INTO staging_nodes (id, latitude, longitude) VALUES %s",
            [(node_ids[i], lat, lon) for i, (lon, lat) in enumerate(nodes)],
            page_size=1000,
        )
        psycopg2.extras.execute_values(
            cur,
            "INSERT INTO staging_route_nodes (route_id, node_id, sequence_order) VALUES %s",
            [
                (route_id, node_ids[node_index], seq)
                for route_id, sequence in route_sequences.items()
                for seq, node_index in enumerate(sequence)
            ],
            page_size=1000,
        )
        psycopg2.extras.execute_values(
            cur,
            "INSERT INTO staging_edges (id, from_node, to_node, route_id, travel_time, distance_km, geom) VALUES %s",
            [
                (edge_ids[i], node_ids[a], node_ids[b], route_id, travel_time, distance_km, wkt)
                for i, (a, b, route_id, travel_time, distance_km, wkt) in enumerate(edges)
            ],
            template="(%s, %s, %s, %s, %s, %s, ST_GeomFromText(%s, 4326))",
            page_size=1000,
        )
        conn.commit()
        print(f"Staged {len(nodes)} nodes, {sum(len(s) for s in route_sequences.values())} route-node links, {len(edges)} edges.")

        # ------------------------------------------------------------------
        # 3. Swap: route upserts + graph replacement in one transaction
        # ------------------------------------------------------------------
        cur.execute("SET LOCAL lock_timeout = '15s'")

        for placemark, row in matches:
            cur.execute("""
                UPDATE routes
                SET name = %s,
                    geom = ST_GeomFromText(%s, 4326),
                    source = 'kmz',
                    source_key = %s,
                    retired_at = NULL,
                    base_price = COALESCE(base_price, %s),
                    crowding_tendency = COALESCE(crowding_tendency, %s)
                WHERE id = %s
            """, (placemark['name'], placemark['geom'].wkt, placemark['source_key'],
                  DEFAULT_BASE_PRICE_SYP, DEFAULT_CROWDING_TENDENCY, row['id']))
            if cur.rowcount != 1:
                raise BuildError(f"Route {row['id']} disappeared during the build; nothing was changed.")

        for placemark in new_placemarks:
            cur.execute("""
                INSERT INTO routes (id, name, type, avg_speed_kmh, base_price, frequency_minutes,
                                    crowding_tendency, geom, source, source_key)
                VALUES (%s, %s, 'bus', %s, %s, NULL, %s, ST_GeomFromText(%s, 4326), 'kmz', %s)
            """, (placemark['route_id'], placemark['name'], AVG_BUS_SPEED_KMH, DEFAULT_BASE_PRICE_SYP,
                  DEFAULT_CROWDING_TENDENCY, placemark['geom'].wkt, placemark['source_key']))

        if to_retire:
            cur.execute(
                "UPDATE routes SET retired_at = NOW() WHERE id = ANY(%s) AND retired_at IS NULL",
                ([r['id'] for r in to_retire],),
            )
        if legacy_to_admin:
            cur.execute(
                "UPDATE routes SET source = 'admin' WHERE id = ANY(%s) AND source IS NULL",
                ([r['id'] for r in legacy_to_admin],),
            )
        if new_route_ids:
            cur.execute("""
                INSERT INTO route_driver_availability (route_id, active_driver_count)
                SELECT unnest(%s::int[]), 0
                ON CONFLICT (route_id) DO NOTHING
            """, (new_route_ids,))

        cur.execute("DELETE FROM edges")
        cur.execute("DELETE FROM route_nodes")
        cur.execute("DELETE FROM nodes")
        cur.execute("INSERT INTO nodes (id, latitude, longitude) SELECT id, latitude, longitude FROM staging_nodes")
        cur.execute("""
            INSERT INTO route_nodes (route_id, node_id, sequence_order)
            SELECT route_id, node_id, sequence_order FROM staging_route_nodes
        """)
        cur.execute("""
            INSERT INTO edges (id, from_node, to_node, route_id, travel_time, distance_km, geom)
            SELECT id, from_node, to_node, route_id, travel_time, distance_km, geom FROM staging_edges
        """)
        cur.execute("""
            INSERT INTO graph_builds (kmz_sha256, kmz_files, kmz_route_count, admin_route_count,
                                      inserted_route_ids, retired_route_ids, node_count, edge_count)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, (kmz_hash, [os.path.basename(p) for p in args.kmz_files], len(kmz_routes), len(admin_routes),
              new_route_ids, [r['id'] for r in to_retire], len(nodes), len(edges)))
        conn.commit()
        print("Graph swapped in.")
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()  # also releases the advisory lock and drops the staging tables

    print("Graph building completed successfully.")


if __name__ == '__main__':
    try:
        main()
    except BuildError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(1)

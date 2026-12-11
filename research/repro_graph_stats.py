"""Offline reproduction of script/build_graph_from_kmz.py (no DB).

Usage: python research/repro_graph_stats.py script/busses.kmz
Needs: shapely, numpy, scikit-learn.

Mirrors the builder's logic step by step and reports the counts the
report cites (candidates, final nodes, directed edges), plus a few
diagnostics the report does not mention.
"""
import math
import os
import sys
import zipfile
from collections import defaultdict
from xml.etree import ElementTree as ET

import numpy as np
from shapely.geometry import LineString, Point
from shapely.ops import nearest_points, substring
from sklearn.cluster import DBSCAN

TRANSFER_DIST_THRESHOLD = 200.0
NODE_MERGE_TOLERANCE = 10.0
# Same env var as the builder; 0 disables densification.
ACCESS_GAP_M = float(os.getenv("GRAPH_ROUTE_ACCESS_GAP_M", "400")) or 1e12
AVG_BUS_SPEED_KMH = 25.0


def haversine(lon1, lat1, lon2, lat2):
    r = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def line_haversine_m(line):
    c = list(line.coords)
    return sum(haversine(*c[i], *c[i + 1]) for i in range(len(c) - 1))


def load_routes(path):
    ns = {"kml": "http://www.opengis.net/kml/2.2"}
    routes = []
    with zipfile.ZipFile(path) as kmz:
        kml = [f for f in kmz.namelist() if f.endswith(".kml")][0]
        root = ET.parse(kmz.open(kml)).getroot()
    for pm in root.findall(".//kml:Placemark", ns):
        name = pm.find("kml:name", ns)
        ls = pm.find(".//kml:LineString", ns)
        if name is None or not name.text or ls is None:
            continue
        ce = ls.find("kml:coordinates", ns)
        if ce is None or not ce.text:
            continue
        pts = []
        for t in ce.text.strip().split():
            p = t.split(",")
            if len(p) >= 2:
                pts.append((float(p[0]), float(p[1])))
        if len(pts) < 2:
            continue
        orig = LineString(pts)
        routes.append({
            "id": len(routes) + 1,
            "name": name.text,
            "orig": orig,
            "simp": orig.simplify(0.0005, preserve_topology=True),
        })
    return routes


def main(path):
    routes = load_routes(path)
    by_id = {r["id"]: r for r in routes}
    print(f"routes loaded: {len(routes)}")
    print(f"raw coordinate points: {sum(len(r['orig'].coords) for r in routes)}")
    print(f"simplified points: {sum(len(r['simp'].coords) for r in routes)}")

    cands = []
    for r in routes:
        c = list(r["simp"].coords)
        cands.append((c[0][0], c[0][1], {r["id"]}))
        if c[-1] != c[0]:
            cands.append((c[-1][0], c[-1][1], {r["id"]}))
    n_endpoints = len(cands)

    n_inter_pts = n_parallel = 0
    overlap_pairs = []  # intersections that are lines -> silently dropped
    for i in range(len(routes)):
        gi, idi = routes[i]["simp"], routes[i]["id"]
        for j in range(i + 1, len(routes)):
            gj, idj = routes[j]["simp"], routes[j]["id"]
            if gi.distance(gj) > TRANSFER_DIST_THRESHOLD / 111000:
                continue
            inter = gi.intersection(gj)
            if not inter.is_empty:
                if inter.geom_type == "Point":
                    pts = [inter]
                elif inter.geom_type == "MultiPoint":
                    pts = list(inter.geoms)
                else:
                    pts = []
                    overlap_pairs.append((idi, idj, inter.geom_type))
                for p in pts:
                    cands.append((p.x, p.y, {idi, idj}))
                    n_inter_pts += 1
                continue
            p1, p2 = nearest_points(gi, gj)
            if haversine(p1.x, p1.y, p2.x, p2.y) < TRANSFER_DIST_THRESHOLD:
                cands.append(((p1.x + p2.x) / 2, (p1.y + p2.y) / 2, {idi, idj}))
                n_parallel += 1
    n_before_dens = len(cands)

    fr = defaultdict(list)
    for lon, lat, rs in cands:
        for rid in rs:
            fr[rid].append(by_id[rid]["simp"].project(Point(lon, lat), normalized=True))
    dens = 0
    for r in routes:
        g = r["simp"]
        L = g.length * 111000.0
        if L <= ACCESS_GAP_M:
            continue
        f = sorted(set(max(0.0, min(1.0, x)) for x in [0.0, 1.0] + fr.get(r["id"], [])))
        for a, b in zip(f, f[1:]):
            gap = (b - a) * L
            if gap <= ACCESS_GAP_M:
                continue
            segs = int(math.ceil(gap / ACCESS_GAP_M))
            for k in range(1, segs):
                pt = g.interpolate(a + (b - a) * k / segs, normalized=True)
                cands.append((pt.x, pt.y, {r["id"]}))
                dens += 1

    X = np.radians(np.array([[lat, lon] for lon, lat, _ in cands]))
    labels = DBSCAN(eps=NODE_MERGE_TOLERANCE / 6371000, min_samples=1,
                    algorithm="ball_tree", metric="haversine").fit_predict(X)
    clusters = defaultdict(list)
    for idx, lab in enumerate(labels):
        clusters[lab].append(idx)
    nodes = []
    for idxs in clusters.values():
        nodes.append((float(np.mean([cands[i][0] for i in idxs])),
                      float(np.mean([cands[i][1] for i in idxs])),
                      set().union(*[cands[i][2] for i in idxs])))

    rnf = defaultdict(dict)
    for nid, (lon, lat, rs) in enumerate(nodes):
        for rid in rs:
            rnf[rid][nid] = by_id[rid]["simp"].project(Point(lon, lat), normalized=True)

    edges = 0
    edge_len_deg = []
    edge_len_hav = []
    adj = defaultdict(set)
    for rid, d in rnf.items():
        items = sorted(d.items(), key=lambda x: x[1])
        g = by_id[rid]["simp"]
        for (n1, f1), (n2, f2) in zip(items, items[1:]):
            if f1 >= f2:
                continue
            sub = substring(g, f1 * g.length, f2 * g.length)
            edge_len_deg.append(sub.length * 111000)
            edge_len_hav.append(line_haversine_m(sub) if len(sub.coords) > 1 else 0.0)
            edges += 2
            adj[n1].add(n2)
            adj[n2].add(n1)

    # connected components of the bus-only graph (no walking edges)
    seen, comps = set(), []
    for s in range(len(nodes)):
        if s in seen:
            continue
        stack, comp = [s], 0
        seen.add(s)
        while stack:
            u = stack.pop()
            comp += 1
            for v in adj[u]:
                if v not in seen:
                    seen.add(v)
                    stack.append(v)
        comps.append(comp)
    comps.sort(reverse=True)

    multi_route = sum(1 for _, _, rs in nodes if len(rs) >= 2)
    deg = np.array(edge_len_deg)
    hav = np.array(edge_len_hav)
    mask = hav > 0
    err = (deg[mask] - hav[mask]) / hav[mask] * 100

    print(f"endpoint candidates: {n_endpoints}")
    print(f"intersection candidates: {n_inter_pts}")
    print(f"close-parallel candidates: {n_parallel}")
    print(f"candidates before densification: {n_before_dens}")
    print(f"densification candidates: {dens}")
    print(f"total candidates: {len(cands)}")
    print(f"final nodes after DBSCAN(10m): {len(nodes)}")
    print(f"  nodes serving >=2 routes (transfer nodes): {multi_route}")
    print(f"directed bus edges: {edges}")
    print(f"route pairs whose overlap was dropped (line intersections): {len(overlap_pairs)}")
    print(f"bus-only connected components: {len(comps)} (largest {comps[:5]})")
    print(f"edge length (deg*111000) vs haversine error %: mean {err.mean():.1f}, "
          f"min {err.min():.1f}, max {err.max():.1f}")
    print(f"edge length median (haversine m): {np.median(hav):.0f}")


if __name__ == "__main__":
    main(sys.argv[1])

"""Builds the graph: links between similar photos, clusters, positions.

- Links: each photo to its nearest neighbors by fingerprint (cosine
  similarity, at least `min_similarity`), plus photos taken within 30
  minutes of each other that look at least a bit alike (same outing).
- Clusters: communities of linked photos (Louvain). Ones smaller than
  `min_cluster` float on their own.
- Positions: clusters laid out by how linked they are, photos around their
  cluster. The app runs light physics from there.
"""

from __future__ import annotations

import math
import random
from collections import Counter
from dataclasses import dataclass
from datetime import timedelta

import networkx as nx
import numpy as np

from .db import Library

MAX_LINKS_PER_PHOTO = 4


@dataclass
class Settings:
    neighbors: int = 8
    min_similarity: float = 0.75
    min_cluster: int = 3
    same_outing: timedelta = timedelta(minutes=30)
    outing_similarity: float = 0.6


def nearest(vectors: np.ndarray, k: int, chunk: int = 1024) -> tuple[np.ndarray, np.ndarray]:
    """For each row: the k most similar other rows and their similarity."""
    n = len(vectors)
    k = min(k, max(n - 1, 0))
    if k == 0:
        return np.zeros((n, 0), dtype=np.int64), np.zeros((n, 0), dtype=np.float32)
    v = vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)
    idx = np.empty((n, k), dtype=np.int64)
    sim = np.empty((n, k), dtype=np.float32)
    for start in range(0, n, chunk):
        s = v[start : start + chunk] @ v.T
        rows = np.arange(s.shape[0])
        s[rows, rows + start] = -2  # not itself
        part = np.argpartition(-s, k - 1, axis=1)[:, :k]
        vals = np.take_along_axis(s, part, axis=1)
        order = np.argsort(-vals, axis=1)
        idx[start : start + chunk] = np.take_along_axis(part, order, axis=1)
        sim[start : start + chunk] = np.take_along_axis(vals, order, axis=1)
    return idx, sim


def build(lib: Library, settings: Settings | None = None, seed: int = 7) -> dict:
    st = settings or Settings()
    n = len(lib.ids)
    g = nx.Graph()
    g.add_nodes_from(range(n))

    idx, sim = nearest(lib.vectors, st.neighbors)
    for i in range(n):
        for j, s in zip(idx[i], sim[i]):
            if s >= st.min_similarity:
                a, b = (i, int(j)) if i < j else (int(j), i)
                g.add_edge(a, b, weight=float(s))

    # Same outing: photos in time order, close together, a bit alike.
    v = lib.vectors / np.maximum(np.linalg.norm(lib.vectors, axis=1, keepdims=True), 1e-9) if n else lib.vectors
    for i in range(1, n):
        if lib.taken[i] - lib.taken[i - 1] <= st.same_outing:
            s = float(v[i] @ v[i - 1])
            if s >= st.outing_similarity:
                w = max(s, g.edges[i - 1, i]["weight"]) if g.has_edge(i - 1, i) else s
                g.add_edge(i - 1, i, weight=w)

    groups = nx.community.louvain_communities(g, weight="weight", seed=seed) if g.number_of_edges() else []
    groups = sorted((sorted(c) for c in groups if len(c) >= st.min_cluster), key=lambda c: lib.taken[c[len(c) // 2]])
    cluster_of: dict[int, int] = {}
    for ci, members in enumerate(groups):
        for m in members:
            cluster_of[m] = ci

    # Clusters' positions: a layout of the clusters themselves, linked by
    # how many photo links run between them.
    cg = nx.Graph()
    cg.add_nodes_from(range(len(groups)))
    for a, b in g.edges():
        ca, cb = cluster_of.get(a), cluster_of.get(b)
        if ca is not None and cb is not None and ca != cb:
            cg.add_edge(ca, cb, weight=cg.edges[ca, cb]["weight"] + 1 if cg.has_edge(ca, cb) else 1)
    spread = 220 * math.sqrt(max(len(groups), 1))
    if len(groups) == 1:
        hubs = {0: (0.0, 0.0)}
    elif groups:
        pos = nx.spring_layout(cg, weight="weight", seed=seed, k=1.2 / math.sqrt(len(groups)))
        hubs = {c: (float(x) * spread, float(y) * spread) for c, (x, y) in pos.items()}
    else:
        hubs = {}

    rng = random.Random(seed)
    nodes = []
    for i, id_ in enumerate(lib.ids):
        c = cluster_of.get(i)
        if c is None:
            a = rng.random() * 2 * math.pi
            r = spread * 1.25 + rng.random() * 120
            x, y = math.cos(a) * r, math.sin(a) * r
        else:
            hx, hy = hubs[c]
            a = rng.random() * 2 * math.pi
            r = math.sqrt(rng.random()) * (40 + 14 * math.sqrt(len(groups[c])))
            x, y = hx + math.cos(a) * r, hy + math.sin(a) * r
        nodes.append({"id": id_, "x": round(x, 1), "y": round(y, 1), "cluster": None if c is None else f"c{c}"})

    # Each photo keeps only its strongest few links, so big libraries
    # stay quick to send and draw.
    kept: set[tuple[int, int]] = set()
    for i in range(n):
        best = sorted(g[i].items(), key=lambda e: -e[1]["weight"])[:MAX_LINKS_PER_PHOTO]
        for j, _ in best:
            kept.add((i, j) if i < j else (j, i))
    links = [{"a": lib.ids[a], "b": lib.ids[b], "w": round(g.edges[a, b]["weight"], 3)} for a, b in sorted(kept)]

    clusters = []
    for ci, members in enumerate(groups):
        members = sorted(members, key=lambda m: lib.taken[m])
        place = Counter(p for m in members if (p := lib.places[m])).most_common(1)
        clusters.append({
            "id": f"c{ci}",
            "label": label(place[0][0] if place else None, lib.taken[members[0]], lib.taken[members[-1]]),
            "photos": [lib.ids[m] for m in members],
            "hub": {"x": round(hubs[ci][0], 1), "y": round(hubs[ci][1], 1)},
            "start": lib.taken[members[0]].isoformat(),
            "end": lib.taken[members[-1]].isoformat(),
        })
    return {"clusters": clusters, "nodes": nodes, "links": links}


_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def label(place: str | None, start, end) -> str:
    """'austin', or the month when there's no place: 'dec 2026'."""
    if place:
        return place.split(",")[0].strip().lower()
    if (start.year, start.month) == (end.year, end.month):
        return f"{_MONTHS[end.month - 1]} {end.year}"
    return f"{_MONTHS[start.month - 1]} – {_MONTHS[end.month - 1]} {end.year}" if start.year == end.year else f"{start.year} – {end.year}"

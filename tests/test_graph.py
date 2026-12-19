from datetime import datetime, timedelta

import numpy as np

from phlox_helper.db import Library
from phlox_helper.graph import Settings, build, label, nearest


def library(groups: int = 3, per: int = 8, seed: int = 1) -> Library:
    """Photos in a few tight groups of look-alikes, each group on its own day."""
    rng = np.random.default_rng(seed)
    centers = rng.normal(size=(groups, 64))
    vecs, ids, taken, places = [], [], [], []
    for g in range(groups):
        for i in range(per):
            vecs.append(centers[g] + rng.normal(scale=0.15, size=64))
            ids.append(f"g{g}-{i}")
            taken.append(datetime(2026, 1 + g, 10, 12) + timedelta(hours=i * 3))
            places.append("Austin, United States" if g == 0 else None)
    # One photo like nothing else.
    vecs.append(rng.normal(size=64) * 5)
    ids.append("lonely")
    taken.append(datetime(2026, 12, 1))
    places.append(None)
    return Library(ids=ids, taken=taken, places=places, vectors=np.asarray(vecs, dtype=np.float32))


def test_nearest_never_picks_itself_and_is_ordered():
    lib = library()
    idx, sim = nearest(lib.vectors, 4, chunk=5)
    assert all(i not in row for i, row in enumerate(idx))
    assert np.all(np.diff(sim, axis=1) <= 1e-6)


def test_groups_become_clusters_and_strays_float():
    lib = library()
    g = build(lib, Settings(min_similarity=0.8))
    assert len(g["clusters"]) == 3
    for c in g["clusters"]:
        prefixes = {p.split("-")[0] for p in c["photos"]}
        assert len(prefixes) == 1, "a cluster mixes groups"
        times = [lib.taken[lib.ids.index(p)] for p in c["photos"]]
        assert times == sorted(times), "photos oldest first"
    lonely = next(n for n in g["nodes"] if n["id"] == "lonely")
    assert lonely["cluster"] is None
    assert len(g["nodes"]) == len(lib.ids)
    # Clusters in time order, labeled by place or month.
    assert [c["label"] for c in g["clusters"]] == ["austin", "feb 2026", "mar 2026"]
    # Links only within the look-alike groups, a few per photo at most.
    assert all(l["a"].split("-")[0] == l["b"].split("-")[0] for l in g["links"])
    assert g["links"], "look-alikes are linked"


def test_empty_and_tiny_libraries():
    empty = Library(ids=[], taken=[], places=[], vectors=np.zeros((0, 512), dtype=np.float32))
    assert build(empty) == {"clusters": [], "nodes": [], "links": []}
    one = Library(ids=["a"], taken=[datetime(2026, 1, 1)], places=[None], vectors=np.ones((1, 8), dtype=np.float32))
    g = build(one)
    assert g["nodes"][0]["cluster"] is None and g["links"] == []


def test_labels():
    d = datetime
    assert label("Austin, United States", d(2026, 1, 1), d(2026, 2, 1)) == "austin"
    assert label(None, d(2026, 3, 1), d(2026, 3, 9)) == "mar 2026"
    assert label(None, d(2026, 3, 1), d(2026, 5, 9)) == "mar – may 2026"
    assert label(None, d(2025, 12, 1), d(2026, 1, 9)) == "2025 – 2026"


def test_named_clusters_carry_their_word():
    class Namer:
        def name(self, vectors):
            return "dog"

    g = build(library(), Settings(min_similarity=0.8), namer=Namer())
    assert [(c["label"], c["word"]) for c in g["clusters"]] == [("dog · austin", "dog"), ("dog", "dog"), ("dog", "dog")]
    assert all("word" not in c for c in build(library(), Settings(min_similarity=0.8))["clusters"])

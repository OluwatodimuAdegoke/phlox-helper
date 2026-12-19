import json
from datetime import datetime, timedelta

import httpx
import numpy as np

from thread_helper import labels
from thread_helper.db import Library
from thread_helper.graph import Settings, build, meters


def fake_ml(dims: int = 512):
    """Immich's AI, faked: each word gets its own direction."""
    def handler(req: httpx.Request) -> httpx.Response:
        from urllib.parse import parse_qs

        text = parse_qs(req.content.decode())["text"][0]
        word = text.removeprefix("a photo of ")
        i = labels.WORDS.index(word)
        v = np.zeros(dims)
        v[i] = 1
        return httpx.Response(200, json={"clip": json.dumps(v.tolist())})

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_clusters_are_named_by_the_closest_word(tmp_path):
    namer = labels.Namer("http://ml", "test-model", tmp_path, client=fake_ml())
    i = labels.WORDS.index("a dog")
    v = np.zeros(512)
    v[i] = 1
    photos = np.vstack([v + np.random.default_rng(1).normal(scale=0.02, size=512) for _ in range(5)]).astype(np.float32)
    assert namer.name(photos) == "dog"
    # Kept on disk: no second round of questions.
    again = labels.Namer("http://ml", "test-model", tmp_path, client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    assert again.name(photos) == "dog"


def test_no_names_without_the_ai(tmp_path):
    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    assert labels.Namer("http://ml", "m", tmp_path, client=down).name(np.ones((3, 512), dtype=np.float32)) is None


def test_photos_at_the_same_spot_link():
    assert 1100 < meters((32.37, -86.30), (32.38, -86.30)) < 1120
    rng = np.random.default_rng(3)
    base = rng.normal(size=32)
    # Somewhat alike (not enough on their own), taken at one spot an hour apart.
    vecs = [base + rng.normal(scale=0.9, size=32) for _ in range(4)]
    t0 = datetime(2026, 6, 1, 10)
    lib = Library(
        ids=["a", "b", "c", "d"],
        taken=[t0 + timedelta(hours=h) for h in range(4)],
        places=[None] * 4,
        vectors=np.asarray(vecs, dtype=np.float32),
        coords=[(32.37, -86.30), (32.3701, -86.3001), (40.0, -70.0), None],
    )
    sims = [float(np.dot(vecs[0] / np.linalg.norm(vecs[0]), vecs[1] / np.linalg.norm(vecs[1])))]
    st = Settings(min_similarity=0.99, outing_similarity=0.99, place_similarity=min(sims) - 0.01, min_cluster=2)
    pairs = {(l["a"], l["b"]) for l in build(lib, st)["links"]}
    assert ("a", "b") in pairs
    assert not any("c" in p for p in pairs)


def test_a_down_ai_is_asked_once_per_while(tmp_path):
    asked = []

    def handler(req):
        asked.append(1)
        return httpx.Response(503)

    namer = labels.Namer("http://ml", "m", tmp_path, client=httpx.Client(transport=httpx.MockTransport(handler)))
    for _ in range(5):
        assert namer.name(np.ones((3, 512), dtype=np.float32)) is None
    assert len(asked) == 1, "not once per cluster"


def test_nearest_in_small_chunks_matches():
    from thread_helper.graph import nearest

    v = np.random.default_rng(5).normal(size=(50, 16)).astype(np.float32)
    a_idx, a_sim = nearest(v, 4, chunk=7)
    b_idx, b_sim = nearest(v, 4)
    assert (a_idx == b_idx).all()
    assert np.allclose(a_sim, b_sim)

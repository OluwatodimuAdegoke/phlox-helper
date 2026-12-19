"""Names for clusters, from Immich's own AI.

Immich's machine-learning service turns words into the same kind of
fingerprint it gives photos. The helper asks it once for a list of
everyday words ("beach", "dog", "birthday", ...), keeps them, and names
each cluster with the word closest to its photos. If the service can't be
reached, clusters keep their place or month name.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import httpx
import numpy as np

log = logging.getLogger("thread_helper")

WORDS = [
    # Places and scenes
    "beach", "the sea", "a lake", "a river", "mountains", "hills", "a forest", "a park", "a garden", "fields",
    "a desert", "snow", "a waterfall", "a city street", "city at night", "buildings", "a bridge", "the sky", "a sunset",
    "a sunrise", "clouds", "the night sky", "a road trip", "a highway", "a train station", "an airport", "a campus",
    "a classroom", "a library", "an office", "a desk", "a home", "a living room", "a kitchen", "a bedroom",
    "a church", "a museum", "a stadium", "a concert", "a festival", "a market", "a shopping mall", "a restaurant",
    "a cafe", "a bar", "a gym", "a swimming pool", "a playground", "a zoo", "an aquarium",
    # People and events
    "selfies", "friends", "family", "a group photo", "a baby", "children", "a wedding", "a birthday party",
    "a graduation", "a party", "a dinner", "a picnic", "a game", "sports", "football", "basketball", "running",
    "hiking", "cycling", "swimming", "dancing", "a performance", "a meeting", "travel",
    # Animals
    "a dog", "a cat", "birds", "a horse", "fish", "wildlife",
    # Things
    "food", "a meal", "dessert", "cake", "coffee", "drinks", "fruit", "flowers", "plants", "trees", "a car",
    "cars", "a bicycle", "a boat", "an airplane", "a train", "shoes", "clothes", "a laptop", "a phone",
    "books", "art", "a painting", "graffiti", "a statue", "toys", "games", "a christmas tree", "decorations",
    "lights", "fireworks",
    # Kinds of picture
    "screenshots", "documents", "receipts", "notes", "a whiteboard", "memes", "text", "a map", "a chart",
    "a close-up", "textures", "patterns",
]


class Namer:
    def __init__(self, url: str, model: str, cache_dir: Path, client: httpx.Client | None = None):
        self.url = url.rstrip("/")
        self.model = model
        self.cache = cache_dir / f"words-{model}.json"
        self.client = client or httpx.Client(timeout=60)
        self._words: list[str] | None = None
        self._vecs: np.ndarray | None = None

    def _encode(self, text: str) -> np.ndarray:
        r = self.client.post(
            f"{self.url}/predict",
            data={"entries": json.dumps({"clip": {"textual": {"modelName": self.model}}}), "text": text},
        )
        r.raise_for_status()
        v = r.json()["clip"]
        if isinstance(v, str):
            v = json.loads(v)
        return np.asarray(v, dtype=np.float32)

    def _load(self) -> bool:
        if self._vecs is not None:
            return True
        try:
            cached = json.loads(self.cache.read_text())
            if cached.get("words") == WORDS:
                self._words, self._vecs = WORDS, np.asarray(cached["vectors"], dtype=np.float32)
                return True
        except (OSError, ValueError, KeyError):
            pass
        try:
            vecs = np.vstack([self._encode(f"a photo of {w}") for w in WORDS])
        except (httpx.HTTPError, KeyError, ValueError) as e:
            log.info("cluster names: Immich's AI isn't reachable (%s); using places and months", e)
            return False
        vecs /= np.maximum(np.linalg.norm(vecs, axis=1, keepdims=True), 1e-9)
        self._words, self._vecs = WORDS, vecs
        try:
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            self.cache.write_text(json.dumps({"words": WORDS, "vectors": vecs.round(5).tolist()}))
        except OSError:
            pass
        return True

    def name(self, vectors: np.ndarray) -> str | None:
        """The word that best fits these photos, or None."""
        if len(vectors) == 0 or not self._load() or self._vecs is None or vectors.shape[1] != self._vecs.shape[1]:
            return None
        v = vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)
        center = v.mean(axis=0)
        center /= max(float(np.linalg.norm(center)), 1e-9)
        scores = self._vecs @ center
        best = int(np.argmax(scores))
        word = self._words[best]
        for article in ("a ", "an ", "the "):
            if word.startswith(article) and word != "the sea":
                word = word[len(article):]
        return word

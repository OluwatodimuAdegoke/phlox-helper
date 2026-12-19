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
import time
from pathlib import Path

import httpx
import numpy as np

log = logging.getLogger("thread_helper")

# How long to wait before asking Immich's AI again after it failed.
RETRY_SECONDS = 600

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
    # More places
    "a hotel room", "a pool party", "a resort", "an island", "a harbor", "a pier", "a lighthouse", "a castle",
    "ruins", "a temple", "a mosque", "a cathedral", "a skyline", "a rooftop", "a balcony", "a backyard",
    "a porch", "a garage", "a workshop", "a hospital", "a parking lot", "a gas station", "a supermarket",
    "a bookstore", "a theater", "a cinema", "a nightclub", "a farm", "a vineyard", "a barn", "a cave", "a canyon",
    "a volcano", "a glacier", "a meadow", "a jungle", "a lakeside cabin", "a campsite", "a tent", "a cityscape",
    "a subway", "a bus", "a road", "a tunnel", "a crowd", "an empty street", "rain", "fog", "a storm", "autumn leaves",
    "spring blossoms", "a winter landscape", "a summer day", "the moon", "stars", "a rainbow",
    # More people and moments
    "a couple", "a portrait", "a mirror selfie", "a baby shower", "a holiday dinner", "thanksgiving", "christmas",
    "halloween costumes", "new year's eve", "a barbecue", "a road trip with friends", "a sleepover", "a date night",
    "a church service", "a ceremony", "a speech", "a presentation", "a conference", "a hackathon", "studying",
    "working on a computer", "cooking", "baking", "gardening", "painting", "drawing", "playing music", "a guitar",
    "a piano", "singing", "video games", "board games", "a puzzle", "reading", "a workout", "yoga", "skiing",
    "snowboarding", "surfing", "skateboarding", "fishing", "camping", "kayaking", "sailing", "a soccer match",
    "tennis", "golf", "baseball", "volleyball", "a race", "a marathon", "boxing", "martial arts",
    # More animals
    "a puppy", "a kitten", "a rabbit", "a hamster", "a parrot", "ducks", "a cow", "sheep", "a goat", "chickens",
    "a deer", "a squirrel", "insects", "a butterfly", "a spider", "a snake", "a lizard", "a turtle", "a lion",
    "an elephant", "a giraffe", "a monkey", "a bear",
    # More things
    "pizza", "a burger", "sushi", "pasta", "rice", "noodles", "a salad", "a sandwich", "breakfast", "ice cream",
    "cookies", "bread", "soup", "a steak", "seafood", "tacos", "street food", "a cocktail", "wine", "beer", "tea",
    "groceries", "a fridge", "furniture", "a sofa", "a bed", "a houseplant", "a candle", "a bouquet", "a gift",
    "balloons", "jewelry", "a watch", "sunglasses", "a bag", "makeup", "a haircut", "a tattoo", "a camera",
    "headphones", "a keyboard", "a monitor", "a computer setup", "code on a screen", "a tablet", "a game console",
    "a motorcycle", "a truck", "a bus stop", "a sign", "a poster", "a ticket", "money", "a package", "tools",
    "a construction site", "electronics", "a robot", "a drone", "a 3d printer", "lego", "a stuffed animal",
    # Kinds of picture
    "screenshots", "documents", "receipts", "notes", "a whiteboard", "memes", "text", "a map", "a chart",
    "a close-up", "textures", "patterns",
]


class Namer:
    def __init__(self, url: str, model: str, cache_dir: Path, client: httpx.Client | None = None):
        self.url = url.rstrip("/")
        self.model = model
        self.cache = cache_dir / f"words-{model}.json"
        self.client = client or httpx.Client(timeout=10)
        self._words: list[str] | None = None
        self._vecs: np.ndarray | None = None
        # After a failure, no new tries until then (so a down or hanging AI
        # service costs one short wait per build, not one per cluster).
        self._retry_after = 0.0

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
        if time.monotonic() < self._retry_after:
            return False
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
            log.info("cluster names: Immich's AI isn't reachable (%s); using places and months for now", e)
            self._retry_after = time.monotonic() + RETRY_SECONDS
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

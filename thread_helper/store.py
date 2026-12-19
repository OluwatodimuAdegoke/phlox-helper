"""Built graphs, one per person, kept on disk so a restart is instant."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Built:
    owner: str
    signature: str
    version: str
    built_at: float
    seconds: float
    photos: int
    clusters: int
    links: int
    body: bytes  # gzipped JSON, sent as is


@dataclass
class OwnerState:
    built: Built | None = None
    building: bool = False
    seen_signature: str | None = None
    error: str | None = None
    wanted: threading.Event = field(default_factory=threading.Event)


class Store:
    def __init__(self, folder: Path):
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)
        self.owners: dict[str, OwnerState] = {}
        self.lock = threading.Lock()
        for f in folder.glob("*.json.gz"):
            meta = folder / (f.name.removesuffix(".json.gz") + ".meta.json")
            try:
                m = json.loads(meta.read_text())
                b = Built(body=f.read_bytes(), **m)
                self.owners[b.owner] = OwnerState(built=b)
            except (OSError, ValueError, TypeError):
                continue

    def state(self, owner: str) -> OwnerState:
        with self.lock:
            return self.owners.setdefault(owner, OwnerState())

    # ── names you gave clusters ──

    def _names_file(self, owner: str) -> Path:
        return self.folder / f"{owner}.names.json"

    def names(self, owner: str) -> list[dict]:
        """[{"name": "lake trip", "photos": [ids]}], newest last."""
        try:
            data = json.loads(self._names_file(owner).read_text())
            return [n for n in data if isinstance(n, dict) and isinstance(n.get("name"), str) and isinstance(n.get("photos"), list)]
        except (OSError, ValueError):
            return []

    def set_name(self, owner: str, photos: list[str], name: str) -> list[dict]:
        """Names the cluster with these photos; an empty name forgets it.
        Replaces names given before to (mostly) the same photos."""
        from .graph import overlap

        keep = [n for n in self.names(owner) if overlap(set(n["photos"]), set(photos)) < 0.5]
        if name.strip():
            keep.append({"name": name.strip()[:60], "photos": sorted(set(photos))})
        tmp = self._names_file(owner).with_suffix(".tmp")
        tmp.write_text(json.dumps(keep))
        os.replace(tmp, self._names_file(owner))
        return keep

    def graph(self, owner: str) -> dict | None:
        b = self.state(owner).built
        return None if b is None else json.loads(gzip.decompress(b.body))

    def save(self, owner: str, signature: str, graph: dict, seconds: float) -> Built:
        doc = {k: v for k, v in graph.items() if k != "version"}
        # From the content, so a rename alone is a new version too.
        version = hashlib.sha256(owner.encode() + json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]
        doc["version"] = version
        body = gzip.compress(json.dumps(doc, separators=(",", ":")).encode(), compresslevel=6)
        b = Built(
            owner=owner,
            signature=signature,
            version=version,
            built_at=time.time(),
            seconds=round(seconds, 2),
            photos=len(graph["nodes"]),
            clusters=len(graph["clusters"]),
            links=len(graph["links"]),
            body=body,
        )
        tmp = self.folder / f"{owner}.json.gz.tmp"
        tmp.write_bytes(body)
        os.replace(tmp, self.folder / f"{owner}.json.gz")
        meta = {k: v for k, v in b.__dict__.items() if k != "body"}
        (self.folder / f"{owner}.meta.json").write_text(json.dumps(meta))
        self.state(owner).built = b
        return b
